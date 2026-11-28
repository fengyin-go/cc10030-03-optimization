"""补卸凭据领域服务：只读展示已签发原件之后确认卸货生成的凭据。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class DischargeVoucherService(BaseModuleService):
    MODULE = "discharge_voucher"
    ENTITY = "补卸凭据"
    OPERATION_TERM = "核销凭据"
    LIST_FIELDS = [
        "凭据号", "签发号", "航次编号", "靠港编号", "货票号", "件数",
        "原件件数", "卸货确认时间", "核销时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["凭据号", "签发号"]
    STATUS_ORDER = ["待核销", "已核销"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
