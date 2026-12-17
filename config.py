import os

BASE_DIR= os.path.dirname(os.path.abspath(__file__))

#存储
DB_PATH=os.path.join(BASE_DIR,'warehouse.db')
TARGET_DIR = os.path.join(BASE_DIR, "target")#元数据
MODELS_DIR = os.path.join(BASE_DIR, "models")
MANIFEST_PATH = os.path.join(TARGET_DIR, "manifest.json")#血缘图
RUN_RESULTS_PATH = os.path.join(TARGET_DIR, "run_results.json")
BASELINE_PATH = os.path.join(TARGET_DIR, "baseline.json")#基线

# ---------------- 造数 ----------------
SEED = 20261201
N_ORDERS = 3000
N_CUSTOMERS = 500
N_PRODUCTS = 80
FACT_START = "2024-01-01"
FACT_END = "2026-11-30"

# 阈值
ROW_COUNT_DROP_RATIO = 0.70      # 行数掉到基线的 70% 以下 → 异常
ROW_COUNT_SPIKE_RATIO = 1.50     # 行数涨到基线的 150% 以上 → 异常
NULL_RATE_LIMIT = 0.05           # 关键列空值率超过 5% → 异常
EVENT_LOOKBACK_DAYS = 7          # 只看最近 7 天的变更事件

MAX_EVIDENCE = 8                 # 证据链最多保留几条

#LLM openai接口
LLM_BASE_URL=os.getenv("CHATBI_BASE_URL","https://api.deepseek.com/v1")
LLM_API_KEY = os.getenv("CHATBI_API_KEY", os.getenv("OPENAI_API_KEY", ""))#替换
LLM_MODEL = os.getenv("CHATBI_MODEL", "deepseek-chat")
LLM_TEMPERATURE = 0.0            # 分诊要确定性，同一故障别给出两种结论
LLM_TIMEOUT = 120
MAX_AGENT_STEPS = 8

# ---------------- M3: 执行层 ----------------
OPS_DB_PATH = os.path.join(BASE_DIR, "ops.db")
FINGERPRINT_WINDOW_MINUTES = 60      # 同指纹在窗口内算同一故障
APPROVAL_TTL_MINUTES = 30            # 审批有效期
MAX_RERUN_MODELS = 12