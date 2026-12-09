"""
ops 子命令：把 M1/M2 的信号 + M3 的审批执行串成一条命令线

    python main.py ops triage --fault drop_column   注入 → 分诊 → 登记 → 申请审批
    python main.py ops list                         待处理事件
    python main.py ops show INC-xxxx                事件详情（含审批与执行）
    python main.py ops approve APR-xxxx             批准
    python main.py ops reject  APR-xxxx             驳回
    python main.py ops execute APR-xxxx             执行（幂等）
"""

import argparse
import json
import sqlite3

import config
from action import approval, executor, policy
from data import seed
from faluts import inject
from incidents import store
from pipline import lineage, quality, runner
from triage import heuristic