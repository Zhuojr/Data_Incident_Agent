import json
from typing import List,Optional
from langchain_core.tools import tool

from triage import tools

MAX_TOOL_OUTPUT = 4000


def _dump(obj):
    #把工具返回值转化为可读的字符串
    text=json.dumps(obj,ensure_ascii=False,default=str)
    if len(text)>MAX_TOOL_OUTPUT:
        text=text[:MAX_TOOL_OUTPUT]+"...(已截断)"
    return text

def make_tools(manifest,run_results,findings,db_path=None):
    @tool
    def get_incident()->str:
        """查看本次 pipeline 运行失败概况：哪些模型失败、哪些被阻塞、第一个失败的是谁。"""
        return _dump(tools.get_incident(run_results, findings))

    @tool
    def get_lineage(model: str) -> str:
        """查看某个模型的上游模型、下游模型和读取的 raw 源表。判断故障范围时先调它。"""
        return _dump(tools.get_lineage(manifest, model))

    @tool
    def get_blast_radius(model: str) -> str:
        """查看某个模型的下游影响面，以及下游每个模型当前的行数。"""
        return _dump(tools.get_blast_radius(manifest, model, db_path=db_path))

    @tool
    def get_recent_changes(tables: List[str]) -> str:
        """查看最近 7 天上游 raw 表的变更事件（删列、清空、重复推送、枚举漂移等）。
        tables 传 raw 表名列表，如 ["raw_orders", "raw_products"]。"""
        return _dump(tools.get_recent_changes(db_path, tables))

    @tool
    def get_quality_findings(model: Optional[str] = None) -> str:
        """查看数据质量检查结果：空表、行数骤降/暴涨、列缺失、关键列空值率。
        可按模型过滤；不传 model 则返回全部。"""
        return _dump(tools.get_quality_findings(findings, model))

    @tool
    def get_sample_rows(table: str, limit: int = 5) -> str:
        """抽样查看某张表的数据，用于确认字段和数据形态。"""
        return _dump(tools.get_sample_rows(db_path, table, limit))

    return [get_incident, get_lineage, get_blast_radius,
            get_recent_changes, get_quality_findings, get_sample_rows]