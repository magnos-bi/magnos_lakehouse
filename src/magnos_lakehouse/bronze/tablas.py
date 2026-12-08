"""Catálogo de tablas de Odoo que se copian a la capa bronze.

Cada entrada es el nombre de la tabla en Postgres (esquema public de la BD maximus).
En Databricks la tabla destino se llama igual: <catalogo>.<esquema_bronze>.<tabla>.
Todas tienen 'id' (clave) y 'write_date' (fecha de última modificación),
que usaremos para leer por lotes y para la carga incremental.
"""

# Agrupadas por área de negocio, solo para leerlas mejor.
TABLAS: list[str] = [
    # Contabilidad
    "account_move",
    "account_move_line",
    "account_payment_term",
    # Ventas y CRM
    "sale_order",
    "sale_order_line",
    "crm_team",
    "crm_team_member",
    "crm_team_quota_history",
    "crm_team_customer_quota_history",
    "crm_team_supplier_quota_history",
    "commercial_category",
    "contact_channel",
    "purchase_quota",
    # Productos
    "product_template",
    "product_product",
    "product_category",
    "product_brand",
    "product_supplierinfo",
    "uom_uom",
    # Inventario
    "stock_move",
    "stock_quant",
    "stock_location",
    "stock_valuation_layer",
    "stock_warehouse_orderpoint",
    # Maestros y configuración
    "res_partner",
    "res_company",
    "res_users",
    "hr_employee",
    "hr_department",
    "ir_property",
]


def seleccionar(nombres: str | None) -> list[str]:
    """Devuelve las tablas a cargar.

    nombres: None o "" -> todas.
             "uom_uom,crm_team" -> solo esas (para probar con pocas).
    Falla si pides una tabla que no está en el catálogo, para no cargar algo por error.
    """
    if not nombres:
        return list(TABLAS)
    pedidas = [n.strip() for n in nombres.split(",") if n.strip()]
    desconocidas = [n for n in pedidas if n not in TABLAS]
    if desconocidas:
        raise ValueError(f"Tablas fuera del catálogo: {desconocidas}")
    return pedidas