"""Ingesta bronze: copia tablas de Odoo (Postgres en veritas) a tablas Delta.

Dos modos:
  completa     Reemplaza la tabla entera. Recoge también los BORRADOS de Odoo.
  incremental  Trae solo lo creado o modificado desde la última carga y lo fusiona
               (MERGE por id). Rápida, pero NO ve los borrados -> completa periódica.
               Si la tabla aún no existe, hace la completa automáticamente.

Marca de agua: max(write_date) de la propia tabla bronze (nunca se desincroniza),
menos un margen de seguridad para operaciones largas de Odoo.

Registro: cada tabla procesada deja una fila en <esquema>._control_ingesta
(cuándo, modo, filas, segundos, marcas, estado y error).

Credenciales: archivos en /Workspace/Users/<usuario>/ (.lab_host, .lab_ssh_key,
.lab_pg_pass). Nunca en el código ni en git.
"""

import argparse
import sys
import time
from contextlib import suppress
from datetime import UTC, datetime, timedelta

import pg8000.dbapi
from databricks.sdk.runtime import spark
from pyspark.sql import functions as F
from pyspark.sql.types import (
    DoubleType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampNTZType,
    TimestampType,
)

from magnos_lakehouse.bronze.tablas import seleccionar
from magnos_lakehouse.bronze.tipos import esquema_spark, leer_columnas, select_por_lotes
from magnos_lakehouse.bronze.tunel import tunel

HUELLA_LAB = "5k5QkjbNxER7wPY7VcTLyjOvHE6CLDftVtADz+M0f64"  # huella pública de veritas
USUARIO_SSH = "databricks"
BASE_DATOS = "maximus"
USUARIO_PG = "databricks_ro"

ESQUEMA_CONTROL = StructType([
    StructField("tabla", StringType()),
    StructField("modo", StringType()),
    StructField("inicio", TimestampType()),
    StructField("segundos", DoubleType()),
    StructField("filas", LongType()),
    StructField("marca_desde", TimestampNTZType()),
    StructField("marca_hasta", TimestampNTZType()),
    StructField("estado", StringType()),
    StructField("error", StringType()),
])


def leer_archivo(ruta: str) -> str:
    with open(ruta, encoding="utf-8") as f:
        return f.read().strip()


def leer_en_lotes(con, tabla: str, destino: str, origen: str, lote: int, desde=None) -> int:
    """Lee la tabla de Postgres por lotes y la escribe en 'destino'.

    desde=None -> todas las filas; desde=fecha -> solo write_date >= fecha.
    El primer lote sobrescribe 'destino'; los siguientes añaden.
    Todo dentro de una foto fija de solo lectura (REPEATABLE READ READ ONLY).
    """
    cur = con.cursor()
    con.rollback()  # empezar limpio, sin transacción previa abierta
    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

    columnas = leer_columnas(cur, tabla)
    esquema = esquema_spark(columnas)
    incremental = desde is not None
    sql = select_por_lotes(tabla, columnas, incremental=incremental)
    pos_id = [c.nombre for c in columnas].index("id")  # dónde está el marcapáginas
    ingestado_en = datetime.now(UTC)

    ultimo_id, total, n_lote = 0, 0, 0
    while True:
        params = (ultimo_id, desde, lote) if incremental else (ultimo_id, lote)
        cur.execute(sql, params)
        filas = cur.fetchall()
        if not filas and n_lote > 0:
            break

        df = (
            spark.createDataFrame([list(f) for f in filas], esquema)
            .withColumn("_ingestado_en", F.lit(ingestado_en).cast("timestamp"))
            .withColumn("_origen", F.lit(origen))
        )
        escritor = df.write.format("delta")
        if n_lote == 0:
            escritor.mode("overwrite").option("overwriteSchema", "true").saveAsTable(destino)
        else:
            escritor.mode("append").saveAsTable(destino)

        n_lote += 1
        total += len(filas)
        print(f"    lote {n_lote}: {total:,} filas", flush=True)
        if len(filas) < lote:
            break  # lote incompleto = no quedan más filas
        ultimo_id = filas[-1][pos_id]

    con.rollback()  # cerrar la transacción de solo lectura
    return total


def marca_de_agua(destino: str):
    """max(write_date) de la tabla bronze, o None si no existe o está vacía."""
    if not spark.catalog.tableExists(destino):
        return None
    return spark.sql(f"SELECT max(write_date) FROM {destino}").first()[0]


def cargar_tabla(con, tabla: str, destino: str, origen: str, lote: int, modo: str, margen_min: int) -> dict:
    """Carga una tabla en el modo pedido. Devuelve los datos para _control_ingesta."""
    marca = marca_de_agua(destino) if modo == "incremental" else None

    if marca is None:
        # Completa: por petición, o porque no hay marca desde la que seguir.
        filas = leer_en_lotes(con, tabla, destino, origen, lote)
        return {"modo": "completa", "filas": filas, "marca_desde": None}

    desde = marca - timedelta(minutes=margen_min)
    print(f"    incremental desde {desde:%Y-%m-%d %H:%M} (marca {marca:%Y-%m-%d %H:%M} − {margen_min} min)")
    cambios = f"{destino}__cambios"  # mesa temporal
    try:
        filas = leer_en_lotes(con, tabla, cambios, origen, lote, desde=desde)
        if filas:
            spark.sql(f"""
                MERGE WITH SCHEMA EVOLUTION INTO {destino} AS t
                USING {cambios} AS s
                ON t.id = s.id
                WHEN MATCHED THEN UPDATE SET *
                WHEN NOT MATCHED THEN INSERT *
            """)
    finally:
        spark.sql(f"DROP TABLE IF EXISTS {cambios}")
    return {"modo": "incremental", "filas": filas, "marca_desde": desde}


def registrar(control: str, fila: dict) -> None:
    """Añade una fila a la tabla de control (la crea la primera vez)."""
    try:
        valores = [fila.get(c.name) for c in ESQUEMA_CONTROL.fields]
        spark.createDataFrame([valores], ESQUEMA_CONTROL).write.mode("append").saveAsTable(control)
    except Exception as e:  # noqa: BLE001 — el registro no debe tumbar la ingesta
        print(f"    (aviso: no se pudo registrar en {control}: {e})", flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description="Ingesta bronze desde Odoo (Postgres de veritas)")
    p.add_argument("--catalog", required=True)
    p.add_argument("--schema", required=True, help="esquema bronze destino")
    p.add_argument("--tablas", default="", help="lista separada por comas; vacío = todas")
    p.add_argument("--modo", choices=["incremental", "completa"], default="incremental")
    p.add_argument("--lote", type=int, default=20000, help="filas por lote")
    p.add_argument("--margen-min", type=int, default=60, help="minutos que se releen hacia atrás")
    a = p.parse_args()

    usuario = spark.sql("SELECT current_user()").first()[0]
    carpeta = f"/Workspace/Users/{usuario}"
    host = leer_archivo(f"{carpeta}/.lab_host")
    llave = f"{carpeta}/.lab_ssh_key"
    clave_pg = leer_archivo(f"{carpeta}/.lab_pg_pass")

    tablas = seleccionar(a.tablas)
    control = f"{a.catalog}.{a.schema}._control_ingesta"
    print(f"Ingesta bronze -> {a.catalog}.{a.schema} · {len(tablas)} tablas · modo {a.modo} · lote {a.lote:,}")

    errores: dict[str, str] = {}
    with tunel(host, USUARIO_SSH, llave, HUELLA_LAB) as puerto:
        con = pg8000.dbapi.connect(
            host="127.0.0.1", port=puerto, database=BASE_DATOS,
            user=USUARIO_PG, password=clave_pg,
        )
        try:
            for i, tabla in enumerate(tablas, 1):
                destino = f"{a.catalog}.{a.schema}.{tabla}"
                inicio, t0 = datetime.now(UTC), time.time()
                fila = {"tabla": tabla, "modo": a.modo, "inicio": inicio, "filas": 0}
                print(f"[{i}/{len(tablas)}] {tabla}", flush=True)
                try:
                    fila.update(cargar_tabla(
                        con, tabla, destino, f"odoo.{BASE_DATOS}.public.{tabla}",
                        a.lote, a.modo, a.margen_min,
                    ))
                    fila["marca_hasta"] = marca_de_agua(destino)
                    fila["estado"] = "OK"
                    print(f"    OK {fila['filas']:,} filas ({fila['modo']}) en {time.time() - t0:.0f}s", flush=True)
                except Exception as e:  # noqa: BLE001 — una tabla rota no para a las demás
                    errores[tabla] = f"{type(e).__name__}: {e}"
                    fila["estado"], fila["error"] = "ERROR", errores[tabla][:2000]
                    print(f"    ERROR {errores[tabla]}", flush=True)
                    with suppress(Exception):  # si la conexión ya está rota, da igual
                        con.rollback()
                fila["segundos"] = round(time.time() - t0, 1)
                registrar(control, fila)
        finally:
            con.close()

    if errores:
        print(f"\nFallaron {len(errores)} tablas: {', '.join(errores)}")
        sys.exit(1)
    print("\nIngesta terminada sin errores.")


if __name__ == "__main__":
    main()