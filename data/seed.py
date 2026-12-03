import os
import random
import sqlite3
from datetime import date, datetime, timedelta

import config

SCHEMA="""
DROP TABLE IF EXISTS raw_order_items;
DROP TABLE IF EXISTS raw_orders;
DROP TABLE IF EXISTS raw_products;
DROP TABLE IF EXISTS raw_customers;
DROP TABLE IF EXISTS raw_change_events;

create table raw_customers(
    customer_id TEXT PRIMARY KEY,
    customer_name   TEXT NOT NULL,
    city            TEXT,
    province        TEXT,
    customer_level  TEXT,
    signup_date     TEXT
);

CREATE TABLE raw_products (
    product_id    TEXT PRIMARY KEY,
    product_name  TEXT NOT NULL,
    category      TEXT NOT NULL,
    brand         TEXT,
    list_price    REAL NOT NULL,
    cost_price    REAL NOT NULL
);

CREATE TABLE raw_orders (
    order_id     TEXT PRIMARY KEY,
    customer_id  TEXT,
    order_date   TEXT NOT NULL,
    status       TEXT NOT NULL,
    channel      TEXT NOT NULL
);

CREATE TABLE raw_order_items (
    order_id    TEXT NOT NULL,
    product_id  TEXT NOT NULL,
    line_no     INTEGER NOT NULL,
    quantity    INTEGER NOT NULL,
    unit_price  REAL NOT NULL
);

-- 上游变更事件（模拟 CDC / 数仓变更日志）。故障注入器往这里写记录，
-- 分诊 Agent 的 get_recent_changes 工具就是读它。
CREATE TABLE raw_change_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    event_time  TEXT NOT NULL,
    table_name  TEXT NOT NULL,
    change_type TEXT NOT NULL,
    column_name TEXT,
    detail      TEXT
);

"""

CITIES=[
    ("北京", "北京市", "华北"), ("上海", "上海市", "华东"),
    ("深圳", "广东省", "华南"), ("广州", "广东省", "华南"),
    ("杭州", "浙江省", "华东"), ("成都", "四川省", "西南"),
    ("武汉", "湖北省", "华中"), ("西安", "陕西省", "西北"),
]
LEVELS = [("普通", 0.60), ("银牌", 0.25), ("金牌", 0.12), ("钻石", 0.03)]
CHANNELS = [("自然搜索", 0.34), ("信息流广告", 0.24), ("直播间", 0.20),
            ("私域社群", 0.13), ("达人带货", 0.09)]
STATUSES = [("paid", 0.55), ("completed", 0.30), ("refunded", 0.08),
            ("cancelled", 0.07)]

CATEGORIES = [
    ("服饰", ["Uniqlo", "Bosie", "Decathlon"], (89, 899)),
    ("3C数码", ["Apple", "Xiaomi", "Anker"], (199, 6999)),
    ("食品生鲜", ["三只松鼠", "蒙牛", "褚橙"], (9, 199)),
    ("家居日用", ["网易严选", "水星家纺", "蓝月亮"], (29, 599)),
    ("美妆个护", ["珀莱雅", "花西子", "欧莱雅"], (39, 899)),
]

def _weighted(pairs):
    '''按权重抽一个值'''
    total=sum(w for _,w in pairs)
    r=random.uniform(0.0,total)
    acc=0.0

    for value,weight in pairs:
        acc+=weight
        if r<=acc:
            return value
    return pairs[-1][0]

def _month_factor(month):
    return {1: 1.15, 2: 0.78, 3: 1.05, 4: 0.95, 5: 1.00, 6: 1.20,
            7: 0.95, 8: 0.90, 9: 0.95, 10: 1.10, 11: 1.60, 12: 1.30}[month]

def _iter_days(start,end):
    cur=start
    while cur<=end:
        yield cur
        cur+=timedelta(days=1)

def build(db_path=None,seed=None):
    """重建整个源系统库，返回各表行数"""
    db_path=db_path or config.DB_PATH
    seed=seed if seed is not None else config.SEED
    random.seed(seed)

    if os.path.exists(db_path):
        os.remove(db_path)

    conn=sqlite3.connect(db_path)
    conn.executescript(SCHEMA)

    # 客户
    customers=[]

    for i in range(1,config.N_CUSTOMERS+1):
        city,province,_region=random.choice(CITIES)
        signup = date(2024, 1, 1) + timedelta(days=random.randint(0, 900))
        customers.append((
            "C%05d" % i,
            "客户%03d" % i,
            city,
            province,
            _weighted(LEVELS),
            signup.isoformat(),
        ))
    conn.executemany(
        "INSERT INTO raw_customers VALUES (?,?,?,?,?,?)", customers)

    # 产品
    products = []
    for i in range(1, config.N_PRODUCTS + 1):
        category, brands, (lo, hi) = random.choice(CATEGORIES)
        list_price = round(random.uniform(lo, hi), 2)
        cost_price = round(list_price * random.uniform(0.40, 0.75), 2)
        products.append((
            "P%03d" % i,
            "%s %s" % (random.choice(brands), category),
            category,
            random.choice(brands),
            list_price,
            cost_price,
        ))
    conn.executemany(
        "INSERT INTO raw_products VALUES (?,?,?,?,?,?)", products)
    # ---------------- 订单 ----------------
    product_prices = {p[0]: p[4] for p in products}
    days = list(_iter_days(
        datetime.strptime(config.FACT_START, "%Y-%m-%d").date(),
        datetime.strptime(config.FACT_END, "%Y-%m-%d").date()))
    weights = [_month_factor(d.month) * (1.22 if d.weekday() >= 5 else 1.0)
               for d in days]

    orders, items = [], []
    order_ids = []
    for i in range(1, config.N_ORDERS + 1):
        d = random.choices(days, weights=weights, k=1)[0]
        order_id = "O%06d" % i
        order_ids.append(order_id)
        orders.append((
            order_id,
            random.choice(customers)[0],
            d.isoformat(),
            _weighted(STATUSES),
            _weighted(CHANNELS),
        ))
        for line_no in range(1, random.choices([1,2,3], weights=[0.4,0.4,0.2], k=1)[0] + 1):
            pid = random.choice(products)[0]
            items.append((
                order_id,
                pid,
                line_no,
                random.choice([1, 1, 1, 2, 2, 3, 5]),
                round(product_prices[pid] * random.uniform(0.70, 1.00), 2),
            ))

    conn.executemany(
        "INSERT INTO raw_orders VALUES (?,?,?,?,?)", orders)
    conn.executemany(
        "INSERT INTO raw_order_items VALUES (?,?,?,?,?)", items)
    conn.commit()

    counts = {}

    for table in ("raw_customers", "raw_products", "raw_orders",
                  "raw_order_items", "raw_change_events"):
        counts[table] = conn.execute(
            "SELECT COUNT(*) FROM %s" % table).fetchone()[0]

    conn.close()
    
    return counts


if __name__ == "__main__":
    result = build()
    print("源系统重建完成：")
    for name, count in result.items():
        print("  %-18s %8d 行" % (name, count))
























