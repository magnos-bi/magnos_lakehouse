"""Traducción de tipos Postgres -> Spark y construcción del SELECT de origen.

Analogía Power Query: es el paso 'Tipo cambiado', pero escrito a mano y explícito,
en lugar de dejar que Spark adivine los tipos mirando los datos.

Reglas:
  - Cada tipo de Postgres tiene un tipo de Spark fijo (diccionario MAPA).
  - Los tipos que Spark no entiende (jsonb, bytea, arrays, interval...) se convierten
    a texto DENTRO de Postgres, en el propio SELECT.
  - Los numeric se fijan a una precisión que Spark acepta (máx. 38 dígitos).
  - 'timestamp without time zone' (Odoo lo guarda en UTC) -> TimestampNTZType,
    sin conversión: bronze es una copia fiel; la hora local se calcula en silver.
"""

from dataclasses import dataclass

from pyspark.sql.types import (
    BooleanType,
    DataType,
    DateType,
    DecimalType,
    DoubleType,
    FloatType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampNTZType,
    TimestampType,
)

# Precisión por defecto para 'numeric' sin precisión declarada (habitual en Odoo):
# 38 dígitos en total, 10 decimales -> hasta 28 dígitos enteros.
NUMERIC_DEFECTO = (38, 10)

# Tipos que pasan tal cual (Postgres los envía en un formato que Spark entiende).
MAPA: dict[str, DataType] = {
    "smallint": IntegerType(),
    "integer": IntegerType(),
    "bigint": LongType(),
    "real": FloatType(),
    "double precision": DoubleType(),
    "boolean": BooleanType(),
    "date": DateType(),
    "timestamp without time zone": TimestampNTZType(),
    "timestamp with time zone": TimestampType(),
    "character varying": StringType(),
    "character": StringType(),
    "text": StringType(),
}


@dataclass(frozen=True)
class Columna:
    nombre: str
    tipo_pg: str
    precision: int | None
    escala: int | None


def leer_columnas(cursor, tabla: str, esquema_pg: str = "public") -> list[Columna]:
    """Columnas legibles de la tabla, en su orden original."""
    cursor.execute(
        """
        SELECT column_name, data_type, numeric_precision, numeric_scale
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        ORDER BY ordinal_position
        """,
        (esquema_pg, tabla),
    )
    columnas = [Columna(*fila) for fila in cursor.fetchall()]
    if not columnas:
        raise ValueError(f"{esquema_pg}.{tabla}: no existe o databricks_ro no puede leerla")
    return columnas


def _precision_numeric(col: Columna) -> tuple[int, int]:
    if col.precision is None:
        return NUMERIC_DEFECTO
    precision = min(col.precision, 38)
    escala = min(col.escala or 0, precision)
    return precision, escala


def tipo_spark(col: Columna) -> DataType:
    """Tipo de Spark para una columna de Postgres. Lo desconocido -> texto."""
    if col.tipo_pg == "numeric":
        return DecimalType(*_precision_numeric(col))
    return MAPA.get(col.tipo_pg, StringType())


def expresion_sql(col: Columna) -> str:
    """Cómo se lee la columna en el SELECT de Postgres."""
    nombre = '"' + col.nombre.replace('"', '""') + '"'  # comillas por si es palabra reservada
    if col.tipo_pg == "numeric":
        p, s = _precision_numeric(col)
        return f"{nombre}::numeric({p},{s}) AS {nombre}"
    if col.tipo_pg == "bytea":
        return f"encode({nombre}, 'base64') AS {nombre}"
    if col.tipo_pg in MAPA:
        return nombre
    return f"{nombre}::text AS {nombre}"  # jsonb, json, ARRAY, interval, uuid, time...


def esquema_spark(columnas: list[Columna]) -> StructType:
    """Esquema de Spark equivalente a la tabla de Postgres."""
    return StructType([StructField(c.nombre, tipo_spark(c), nullable=True) for c in columnas])


def select_por_lotes(
    tabla: str,
    columnas: list[Columna],
    esquema_pg: str = "public",
    incremental: bool = False,
) -> str:
    """SELECT que lee un lote de filas ordenadas por id, a partir de un id dado.

    Paginación por clave ('keyset'): cada lote pide 'los siguientes N con id > último id'.
    Es como leer un libro con marcapáginas: no vuelves a contar desde la página 1
    en cada lote, como haría OFFSET.

    Parámetros al ejecutar:
      completa:     (ultimo_id, tamano_lote)
      incremental:  (ultimo_id, desde_write_date, tamano_lote)
    """
    lista = ",\n       ".join(expresion_sql(c) for c in columnas)
    filtro = "WHERE id > %s"
    if incremental:
        filtro += " AND write_date >= %s"  # solo lo creado o modificado desde la marca
    return (
        f'SELECT {lista}\nFROM "{esquema_pg}"."{tabla}"\n'
        f"{filtro}\nORDER BY id\nLIMIT %s"
    )