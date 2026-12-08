"""Ingesta bronze: copia tablas de Odoo (Postgres en veritas) a tablas Delta.

Receta por tabla:
  1. Túnel SSH hasta Postgres (tunel.py).
  2. Transacción REPEATABLE READ READ ONLY: foto fija de la BD y prohibido escribir.
  3. Columnas y tipos explícitos (tipos.py).
  4. Lectura en lotes ordenados por id (marcapáginas, sin OFFSET).
  5. Cada lote -> DataFrame -> Delta. El primero sobrescribe; los siguientes añaden.
  6. Columnas de control: _ingestado_en (cuándo) y _origen (de dónde).

Carga COMPLETA: cada ejecución reemplaza la tabla entera. La incremental
(write_date + MERGE por id) llegará en un paso posterior.

Credenciales: archivos en /Workspace/Users/<usuario>/ (.lab_host, .lab_ssh_key,
.lab_pg_pass). Nunca en el código ni en git.
"""

import argparse
import sys
import time
from contextlib import suppress
from datetime import UTC, datetime

import pg8000.dbapi
from databricks.sdk.runtime import spark
from pyspark.sql import functions as F

from magnos_lakehouse.bronze.tablas import seleccionar
from magnos_lakehouse.bronze.tipos import esquema_spark, leer_columnas, select_por_lotes
from magnos_lakehouse.bronze.tunel import tunel

HUELLA_LAB = "5k5QkjbNxER7wPY7VcTLyjOvHE6CLDftVtADz+M0f64"  # huella pública de veritas
USUARIO_SSH = "databricks"
BASE_DATOS = "maximus"
USUARIO_PG = "databricks_ro"


def leer_archivo(ruta: str) -> str:
    with open(ruta, encoding="utf-8") as f:
        return f.read().strip()


def cargar_tabla(con, tabla: str, destino: str, origen: str, lote: int) -> int:
    """Copia una tabla completa en lotes. Devuelve el número de filas escritas."""
    cur = con.cursor()
    con.rollback()  # empezar limpio, sin transacción previa abierta
    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

    columnas = leer_columnas(cur, tabla)
    esquema = esquema_spark(columnas)
    sql = select_por_lotes(tabla, columnas)
    pos_id = [c.nombre for c in columnas].index("id")  # dónde está el marcapáginas
    ingestado_en = datetime.now(UTC)

    ultimo_id, total, n_lote = 0, 0, 0
    while True:
        cur.execute(sql, (ultimo_id, lote))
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
            # El primer lote crea o reemplaza la tabla (aunque venga vacía).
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


def main() -> None:
    p = argparse.ArgumentParser(description="Ingesta bronze desde Odoo (Postgres de veritas)")
    p.add_argument("--catalog", required=True)
    p.add_argument("--schema", required=True, help="esquema bronze destino")
    p.add_argument("--tablas", default="", help="lista separada por comas; vacío = todas")
    p.add_argument("--lote", type=int, default=20000, help="filas por lote")
    a = p.parse_args()

    usuario = spark.sql("SELECT current_user()").first()[0]
    carpeta = f"/Workspace/Users/{usuario}"
    host = leer_archivo(f"{carpeta}/.lab_host")
    llave = f"{carpeta}/.lab_ssh_key"
    clave_pg = leer_archivo(f"{carpeta}/.lab_pg_pass")

    tablas = seleccionar(a.tablas)
    print(f"Ingesta bronze -> {a.catalog}.{a.schema} · {len(tablas)} tablas · lote {a.lote:,}")

    errores: dict[str, str] = {}
    with tunel(host, USUARIO_SSH, llave, HUELLA_LAB) as puerto:
        con = pg8000.dbapi.connect(
            host="127.0.0.1", port=puerto, database=BASE_DATOS,
            user=USUARIO_PG, password=clave_pg,
        )
        try:
            for i, tabla in enumerate(tablas, 1):
                destino = f"`{a.catalog}`.`{a.schema}`.`{tabla}`"
                inicio = time.time()
                print(f"[{i}/{len(tablas)}] {tabla}", flush=True)
                try:
                    filas = cargar_tabla(con, tabla, destino, f"odoo.{BASE_DATOS}.public.{tabla}", a.lote)
                    print(f"    OK {filas:,} filas en {time.time() - inicio:.0f}s", flush=True)
                except Exception as e:  # noqa: BLE001 — una tabla rota no para a las demás
                    errores[tabla] = f"{type(e).__name__}: {e}"
                    print(f"    ERROR {errores[tabla]}", flush=True)
                    with suppress(Exception):  # si la conexión ya está rota, da igual
                        con.rollback()
        finally:
            con.close()

    if errores:
        print(f"\nFallaron {len(errores)} tablas: {', '.join(errores)}")
        sys.exit(1)
    print("\nIngesta terminada sin errores.")


if __name__ == "__main__":
    main()