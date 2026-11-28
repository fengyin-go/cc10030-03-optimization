"""货物登记领域服务：跨模块业务链路（航次→货物、货物→舱单/补卸/交接）校验。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import check_cargo_tonnage, voyage_not_completed
from app.services.manifest_issue import (
    board_for_issue,
    ensure_discharge_voucher,
    find_issued_manifest_for_voyage,
    normalise,
    verify_handover,
)


class CargoService(BaseModuleService):
    MODULE = "cargo"
    ENTITY = "货物"
    OPERATION_TERM = "确认装载"
    LIST_FIELDS = [
        "货物品名", "托运方", "件数", "总吨数", "装载航次", "装货港", "卸货港", "备注说明",
        "货票号", "关联签发号", "补卸凭据号", "交接状态",
    ]
    REQUIRED_FIELDS = ["货物品名", "托运方", "件数"]
    STATUS_ORDER = ["草稿", "待装载", "已装载", "已卸货"]
    ACTION_RULES = {"确认装载": "已装载", "调整数量": "已装载", "确认卸货": "已卸货"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        # 跨模块校验必须在创建条目之前执行，避免自身条目被重复计入吨位

        # 跨模块校验：装载航次必须存在且未完成
        voyage_id = values.get("装载航次", "")
        if voyage_id:
            ok, msg = voyage_not_completed(voyage_id)
            if not ok:
                return None, f"货物登记失败：{msg}"

        # 跨模块校验：总吨位不能超过船舶载重吨
        tonnage_str = str(values.get("总吨数", "0"))
        try:
            tonnage = float(tonnage_str)
        except (ValueError, TypeError):
            tonnage = 0.0
        if tonnage > 0 and voyage_id:
            ok, msg = check_cargo_tonnage(voyage_id, tonnage)
            if not ok:
                return None, f"货物登记失败：{msg}"

        # 基础必填校验和创建
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        entry["交接状态"] = ""
        return entry, []

    def run_action(self, entry_id: int, action: str, remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "确认卸货":
            return self._discharge(entry)
        if action == "交接核销":
            return self._handover(entry, remark)
        return super().run_action(entry_id, action)

    def _discharge(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        # 只有签发过舱单的航次才需要补卸凭据；无签发的普通卸货沿用原状态流转
        result, msg = super().run_action(int(entry["id"]), "确认卸货")
        if result is None:
            return None, msg

        manifest = find_issued_manifest_for_voyage(entry.get("装载航次"))
        if manifest is None:
            return result, f"{msg}；该航次尚未签发舱单，不需要补卸凭据"

        voucher, created = ensure_discharge_voucher(entry)
        if voucher is None:
            return result, (
                f"{msg}；该票不在签发原件 {normalise(manifest.get('签发号'))} 的货票清单内，"
                "不能挂到这张原件下，请按新货票另行签发后再生成凭据"
            )

        board = board_for_issue(normalise(manifest.get("签发号"))) or {}
        prefix = "已生成补卸凭据" if created else "该票已有补卸凭据，未重复生成"
        return result, (
            f"{msg}；{prefix} {voucher.get('凭据号')}（签发号 {voucher.get('签发号')}，"
            f"{voucher.get('货票号')}票 {voucher.get('件数')}件）。{board.get('message', '')}"
        )

    def _handover(self, entry: dict[str, Any], remark: str | None) -> tuple[dict[str, Any] | None, str]:
        issue_no, voucher_no = self._handover_refs(entry, remark)
        if not issue_no or not voucher_no:
            return None, (
                "交接失败：缺少签发号或补卸凭据号，请先生成补卸凭据，"
                "或在备注中写明「签发号=… 凭据号=…」"
            )
        payload, message = verify_handover(voucher_no, issue_no)
        if payload is None:
            return None, message
        entry = self.get_entry(int(entry["id"])) or entry
        return entry, message

    @staticmethod
    def _handover_refs(entry: dict[str, Any], remark: str | None) -> tuple[str, str]:
        issue_no = normalise(entry.get("关联签发号"))
        voucher_no = normalise(entry.get("补卸凭据号"))

        tokens: dict[str, str] = {}
        plain: list[str] = []
        for chunk in str(remark or "").replace("，", " ").replace(",", " ").replace("；", " ").replace(";", " ").split():
            if "=" in chunk or "：" in chunk:
                key, _, value = chunk.replace("：", "=").partition("=")
                tokens[key.strip()] = value.strip()
            else:
                plain.append(chunk.strip())

        issue_no = tokens.get("签发号") or issue_no
        voucher_no = tokens.get("凭据号") or tokens.get("补卸凭据号") or voucher_no

        for token in plain:
            if token.startswith("BD-"):
                voucher_no = voucher_no or token
            elif token.upper().startswith("M") and not issue_no:
                issue_no = token
        return issue_no, voucher_no
