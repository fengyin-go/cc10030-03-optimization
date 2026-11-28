"""交接核销记录领域服务：留存每次凭据核销的签发号、航次和靠港口径。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class HandoverLogService(BaseModuleService):
    MODULE = "handover_log"
    ENTITY = "交接记录"
    OPERATION_TERM = "核对交接"
    LIST_FIELDS = [
        "交接单号", "凭据号", "签发号", "航次编号", "靠港编号",
        "货票号", "件数", "核销时间", "核销人员", "备注说明",
    ]
    REQUIRED_FIELDS = ["交接单号", "凭据号", "签发号"]
    STATUS_ORDER = ["待核对", "已核销"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
