# Data Incident Agent

一个可复现、可评测的数据链路故障分诊 Agent MVP。

当数仓任务失败或数据静默异常时，这个项目会把三类信号组合起来定位根因：

1. 模型执行状态：失败模型与被阻塞的下游
2. 血缘关系：上游模型、下游影响面、追溯到的 raw 源表
3. 质量与变更信号：行数、空值率、列缺失、上游变更事件

然后用规则引擎或 LLM Agent 输出统一结构的分诊报告，并支持后续的故障登记、审批与幂等重跑。

---


## 核心特性

- 本地造数：固定随机种子生成可复现的订单、客户、商品与变更事件数据
- 迷你 dbt：解析 `{{ ref() }}`、拓扑排序、物化模型、生成 manifest 与 run_results
- 血缘分析：支持上游、下游、影响面和 raw 源表追溯
- 质量基线：检测空表、行数骤降/暴涨、列缺失和关键列空值率
- 故障注入：覆盖删列、空值激增、同步不全、清表、枚举漂移、重复推送
- 多引擎分诊：规则引擎、手写 LLM Agent、LangChain Agent
- 统一报告：三种引擎输出同构 JSON 报告，便于评测和对比
- 执行层：故障指纹去重、审批令牌、动作白名单、幂等重跑
- dbt 适配：可读取 dbt manifest/run_results，对真实 dbt 项目进行分诊
- OpenLineage 适配：可将 OpenLineage 事件转换成内部变更事件
- 跨库访问：SQLite / DuckDB 按文件魔数自动识别，DuckDB 支持 attach SQLite 源库

---

## 架构

```text
入口层
  main.py / dbt_cli.py
        |
数据层
  data/seed.py + models/*.sql
        |
执行层
  pipline/runner.py
  topology sort + materialize + manifest + baseline
        |
        +--> 血缘层：pipline/lineage.py
        |      上游 / 下游 / 影响面 / raw 源表
        |
        +--> 质量层：pipline/quality.py
               空表 / 行数 / 列 / 空值率
        |
信号层
  faluts/inject.py + raw_change_events
        |
决策层
  triage/
    heuristic.py   规则基线
    agent.py       手写 LLM function calling 循环
    agent_lc.py    LangChain Agent
        |
动作层
  incidents/ + action/
  指纹去重 / 审批 / 幂等执行 / 质量验证
        |
评测层
  eval/
  12 场景 + 4 指标 + 引擎消融
```

旁路适配：

```text
dbt 项目 → dbt_adapter.py + openlineage.py → 同一套血缘 / 分诊 / 评测
```

---

## 目录结构

```text
Data_Incident_Agent/
├── main.py                  主入口：build / incident / faults / eval / ops / dbt
├── dbt_cli.py               dbt 模式入口
├── config.py                路径、阈值、LLM、执行层配置
├── data/
│   └── seed.py              造数脚本
├── models/
│   ├── staging/             4 个 staging 模型
│   ├── intermediate/        3 个 intermediate 模型
│   └── mart/                5 个 mart 模型
├── pipline/
│   ├── runner.py            模型执行、拓扑排序、artifact 写入
│   ├── lineage.py           血缘与影响面
│   ├── quality.py           质量检查
│   ├── warehouse.py         SQLite / DuckDB 访问层
│   ├── dbt_adapter.py       dbt manifest/run_results 适配
│   └── openlineage.py       OpenLineage 事件解析
├── faluts/
│   └── inject.py            6 类故障注入
├── triage/
│   ├── tools.py             公共工具与 TOOL_SPECS
│   ├── heuristic.py         规则分诊
│   ├── llm_client.py        OpenAI 兼容 HTTP 客户端
│   ├── agent.py             手写 LLM Agent
│   ├── agent_lc.py          LangChain Agent
│   └── tools_lc.py          LangChain @tool 封装
├── action/
│   ├── policy.py            动作白名单
│   ├── approval.py          审批令牌
│   ├── executor.py          幂等执行
│   └── ops_cli.py           ops 子命令
├── incidents/
│   ├── fingerprint.py       故障指纹
│   └── store.py             事件存储
├── eval/
│   ├── cases.py             12 个评测场景
│   └── run_eval.py          评测 runner
├── tests/                   单元测试与测试夹具
├── docs/
│   └── README.md            本文件
├── warehouse.db             生成的数仓，不提交
├── ops.db                   生成的审计库，不提交
└── target/                  运行产物，不提交
```


---

## 快速开始

### 环境

推荐 Python 3.9+。

核心流程只依赖 Python 标准库。

可选依赖：

```powershell
pip install langchain langchain-openai
pip install duckdb
```

用途：

- `langchain` / `langchain-openai`：运行 `--engine langchain`
- `duckdb`：读取 dbt 生成的 DuckDB 数仓
- LLM 引擎本身使用标准库 `urllib`，不需要 `openai` SDK

### 初始化

在项目根目录执行：

```powershell
python main.py build
```

该命令会：

1. 重建 `warehouse.db`
2. 运行 12 个模型
3. 写入 `target/manifest.json` 和 `target/run_results.json`
4. 保存 `target/baseline.json`
5. 执行一次质量检查

注意：`build` 会覆盖现有数据库。

---

## 常用命令

### 查看故障类型

```powershell
python main.py faults
```

支持：

```text
drop_column      上游删除字段
null_spike       上游关键字段空值激增
row_drop         上游同步只到达部分数据
truncate         上游表被清空
value_drift      枚举值大小写漂移
duplicate_rows   上游重复推送
```

### 注入故障并分诊

规则引擎，无需 API Key：

```powershell
python main.py incident --fault drop_column --engine rules
```

指定表和字段：

```powershell
python main.py incident --fault drop_column --table raw_products --column cost_price --engine rules
```

额外打印 JSON：

```powershell
python main.py incident --fault duplicate_rows --engine rules --json
```

### 运行评测

```powershell
python main.py eval --engine rules
python main.py eval --engine llm
python main.py eval --engine langchain
python main.py eval --engine both
```

### 执行层演示

```powershell
python main.py ops triage --fault drop_column
python main.py ops list
python main.py ops show INC-xxxxxxxx
python main.py ops approve APR-xxxxxxxx --approver human --note "确认回滚"
python main.py ops execute APR-xxxxxxxx
```

### dbt 模式

```powershell
python main.py dbt `
  --manifest ./target/manifest.json `
  --run-results ./target/run_results.json `
  --db ./warehouse.db
```

DuckDB 场景可附加 SQLite 源库：

```powershell
python main.py dbt `
  --manifest ../dbt_project/target/manifest.json `
  --run-results ../dbt_project/target/run_results.json `
  --db ../dbt_project/target/bi_demo.duckdb `
  --attach src=./warehouse.db
```

---

## 配置

主要配置集中在 `config.py`。

| 配置组 | 关键项 | 说明 |
|---|---|---|
| 路径 | `DB_PATH`、`TARGET_DIR`、`MODELS_DIR` | 基于项目根目录拼接 |
| 造数 | `SEED`、`N_ORDERS`、`N_CUSTOMERS`、`N_PRODUCTS` | 固定种子保证可复现 |
| 阈值 | `ROW_COUNT_DROP_RATIO`、`ROW_COUNT_SPIKE_RATIO`、`NULL_RATE_LIMIT` | 质量检查判据 |
| LLM | `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` | 环境变量优先 |
| 执行层 | `OPS_DB_PATH`、`APPROVAL_TTL_MINUTES`、`FINGERPRINT_WINDOW_MINUTES` | 去重与审批 |

### LLM 环境变量

PowerShell：

```powershell
$env:CHATBI_API_KEY = "你的API_KEY"
$env:CHATBI_BASE_URL = "https://api.deepseek.com/v1"
$env:CHATBI_MODEL = "deepseek-chat"
```

bash：

```bash
export CHATBI_API_KEY="你的API_KEY"
export CHATBI_BASE_URL="https://api.deepseek.com/v1"
export CHATBI_MODEL="deepseek-chat"
```

读取顺序：

```text
CHATBI_API_KEY → OPENAI_API_KEY → 空字符串
```

不要将真实 API Key 写入源码、文档、测试或 IDE 配置。

---

## 数据模型

### raw 表

| 表 | 说明 |
|---|---|
| `raw_customers` | 客户原始表 |
| `raw_products` | 商品原始表 |
| `raw_orders` | 订单原始表 |
| `raw_order_items` | 订单明细 |
| `raw_change_events` | 上游变更事件，由故障注入器或 OpenLineage 写入 |

### 12 个模型

| 层 | 模型 |
|---|---|
| staging | `stg_customers`、`stg_products`、`stg_orders`、`stg_order_items` |
| intermediate | `int_customer_orders`、`int_order_lines`、`int_daily_orders` |
| mart | `fct_order_lines`、`dim_customers`、`mart_daily_revenue`、`mart_category_revenue`、`mart_customer_value` |

### 运行产物

| 文件 | 说明 | 消费方 |
|---|---|---|
| `manifest.json` | 模型图、列、行数 | 血缘分析、分诊 |
| `run_results.json` | 每个模型的状态、错误、耗时 | 失败检测、影响面 |
| `baseline.json` | 干净运行的行数与列 | 质量检查 |
| `warehouse.db` | SQLite 数仓 | 模型物化与查询 |
| `ops.db` | 事件、审批、执行记录 | 执行层 |


---

## 分诊报告结构

三种引擎输出同构报告：

```json
{
  "status": "incident",
  "root_cause_model": "stg_products",
  "root_cause_event": {
    "table_name": "raw_products",
    "change_type": "drop_column",
    "column_name": "cost_price"
  },
  "confidence": "high",
  "blast_radius": ["int_order_lines", "fct_order_lines"],
  "action": "恢复字段并重跑受影响模型",
  "evidence": ["事实1", "事实2"]
}
```

模型执行状态：

| 状态 | 含义 |
|---|---|
| `ok` | 执行成功 |
| `failed` | 模型自身执行失败，是根因候选 |
| `blocked` | 上游失败导致未执行，是影响面而非根因 |

质量检查类型：

```text
empty_table
row_count_drop
row_count_spike
column_missing
null_rate
```

---

## 评测

评测包含 12 个场景：

- 6 类故障 × 2 个变体
- 1 个干净场景，用于误报检测

指标：

| 指标 | 定义 |
|---|---|
| 根因命中（严格） | 根因模型、源表、变更类型全部正确 |
| 影响面 Jaccard | 预测下游集合与标签集合的交集除以并集 |
| 干净场景误报 | 干净场景被误判为故障 |
| 耗时 / token | 单场景平均耗时与总 token |

一次本地实测结果：

```text
规则引擎：12/12，Jaccard 1.000，误报 0/1，平均 78 ms，0 token
LLM 引擎：12/12，Jaccard 1.000，误报 0/1，平均 5054 ms，108495 token
```

这组结果说明链路可用，但评测集对规则和 LLM 没有区分度。后续适合加入复合故障、干扰事件和延迟到达场景。

---

## 测试

```powershell
python -m unittest discover -s tests
```

未安装 LangChain 时，`tests/test_agent_langchain.py` 可能失败，可以先跳过该文件或安装：

```powershell
pip install langchain langchain-openai
```

---

## 设计决策

| 问题 | 选择 | 代价 |
|---|---|---|
| 数据不可复现 | 固定随机种子与本地造数 | 数据较理想化 |
| 依赖 dbt 才能开发 | 自建 mini-dbt 与内部 manifest 契约 | 需要维护 SQL 解析 |
| LLM 结果不稳定 | 规则优先，LLM 可选 | 维护多套引擎 |
| 执行有风险 | 白名单动作、审批令牌、幂等键 | 演示多一步审批 |
| 接真实 dbt 项目 | 写适配层，不改变内部契约 | 列级血缘需额外方案 |
| 数仓类型不同 | SQLite / DuckDB 访问层 | 多一层抽象 |

---

## Roadmap

- 增加复合故障与干扰场景，提高评测区分度
- 统一重命名 `pipline`、`faluts`
- 补充更细粒度的列级血缘
- 增加 LangChain 引擎的稳定性测试
- 为 dbt 模式补充更完整的自动基线生成流程
- 增加 action 的回滚策略与更细的权限控制

---


