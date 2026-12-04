BLAST_STG_PRODUCTS = ["int_order_lines", "fct_order_lines",
                      "mart_category_revenue", "mart_customer_value",
                      "mart_daily_revenue"]
BLAST_STG_CUSTOMERS = ["int_customer_orders", "dim_customers",
                       "fct_order_lines", "mart_category_revenue",
                       "mart_customer_value", "mart_daily_revenue"]
BLAST_STG_ORDERS = ["int_customer_orders", "dim_customers", "int_daily_orders",
                    "fct_order_lines", "mart_category_revenue",
                    "mart_customer_value", "mart_daily_revenue"]
BLAST_STG_ORDER_ITEMS = ["int_order_lines", "fct_order_lines",
                         "mart_category_revenue", "mart_customer_value",
                         "mart_daily_revenue"]

def _case(case_id, kind, table, column, model, blast, change_type=None):
    return {
        "id": case_id,
        "fault": {"kind": kind, "table": table, "column": column},
        "expect": {
            "status": "incident",
            "model": model,
            "event_table": table,
            "change_type": change_type or kind,
            "blast": blast,
        },
    }


CASES = [
    # ---- 结构性变更：下游 SQL 直接报错 ----
    _case("C01", "drop_column", "raw_products", "cost_price",
          "stg_products", BLAST_STG_PRODUCTS),
    _case("C02", "drop_column", "raw_customers", "city",
          "stg_customers", BLAST_STG_CUSTOMERS),

    # ---- 静默丢数据：SQL 不报错，join key 变 NULL ----
    _case("C03", "null_spike", "raw_orders", "customer_id",
          "stg_orders", BLAST_STG_ORDERS),
    _case("C04", "null_spike", "raw_order_items", "product_id",
          "stg_order_items", BLAST_STG_ORDER_ITEMS),

    # ---- 同步不全：行数骤降 ----
    _case("C05", "row_drop", "raw_order_items", None,
          "stg_order_items", BLAST_STG_ORDER_ITEMS),
    _case("C06", "row_drop", "raw_orders", None,
          "stg_orders", BLAST_STG_ORDERS),

    # ---- 上游清空 ----
    _case("C07", "truncate", "raw_orders", None,
          "stg_orders", BLAST_STG_ORDERS),
    _case("C08", "truncate", "raw_order_items", None,
          "stg_order_items", BLAST_STG_ORDER_ITEMS),

    # ---- 枚举漂移：staging 正常，聚合层过滤条件失效 ----
    _case("C09", "value_drift", "raw_orders", "status",
          "int_daily_orders", ["mart_daily_revenue"]),

    # ---- 重复推送：行数暴涨 ----
    _case("C10", "duplicate_rows", "raw_orders", None,
          "stg_orders", BLAST_STG_ORDERS),
    _case("C11", "duplicate_rows", "raw_order_items", None,
          "stg_order_items", BLAST_STG_ORDER_ITEMS),

    # ---- 干净场景：用来测误报 ----
    {
        "id": "C12",
        "fault": None,
        "expect": {"status": "no_incident"},
    },
]


def by_id(case_id):
    for case in CASES:
        if case["id"] == case_id:
            return case
    raise KeyError(case_id)