"""已签发舱单原件与补卸凭据的领域逻辑。

这里的规则和普通模块状态流转分开：

* 舱单第一次签发时生成一份不可变的``原件快照``，后续货票状态变化、
  重新下载都不会改写它；
* 货票后来确认卸货时，只按“舱单 + 货票”生成一张补卸凭据，重试不会
  重复出凭据；
* 交接核销必须同时命中同一签发号、同一航次和同一次靠港，另一航次的
  卸货凭据不会被接受。
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import datetime
from typing import Any, Iterable

from app.store import store

ISSUED_STATUS = "已签发"
VOUCHER_MODULE = "discharge_voucher"
HANDOVER_MODULE = "handover_log"


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def next_id(module: str) -> int:
    return max((as_int(row.get("id"), 0) for row in store.rows(module)), default=0) + 1


def normalise(value: Any) -> str:
    return str(value if value is not None else "").strip()


def find_manifest_by_issue(issue_no: str) -> dict[str, Any] | None:
    target = normalise(issue_no)
    if not target:
        return None
    for row in store.rows("manifest"):
        if normalise(row.get("签发号")) == target:
            return row
    return None


def find_voucher(voucher_no: str) -> dict[str, Any] | None:
    target = normalise(voucher_no)
    if not target:
        return None
    for row in store.rows(VOUCHER_MODULE):
        if normalise(row.get("凭据号")) == target:
            return row
    return None


def vouchers_for_manifest(manifest_id: int) -> list[dict[str, Any]]:
    return [
        row for row in store.rows(VOUCHER_MODULE)
        if as_int(row.get("舱单编号")) == as_int(manifest_id)
    ]


def find_issued_manifest_for_voyage(voyage_id: Any) -> dict[str, Any] | None:
    for row in store.rows("manifest"):
        if row.get("status") != ISSUED_STATUS:
            continue
        if normalise(row.get("航次编号")) == normalise(voyage_id):
            return row
    return None


def derive_port_call_ref(voyage_id: Any) -> str:
    """取航次下已确认的靠港记录，作为本次核销的靠港口径。"""
    candidates = [
        row for row in store.rows("port_call")
        if normalise(row.get("航次编号")) == normalise(voyage_id)
    ]
    if not candidates:
        return ""
    candidates.sort(key=lambda row: (row.get("status") != "已确认", as_int(row.get("id"))))
    chosen = candidates[0]
    return normalise(chosen.get("靠港编号")) or str(chosen.get("id", ""))


def ticket_label(cargo: dict[str, Any], index: int) -> str:
    explicit = normalise(cargo.get("货票号"))
    if explicit:
        return explicit
    if index < 26:
        return chr(ord("A") + index)
    return f"T{index + 1}"


def normalise_ticket(cargo: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "货票号": ticket_label(cargo, index),
        "货物编号": as_int(cargo.get("id")),
        "货物品名": cargo.get("货物品名", ""),
        "托运方": cargo.get("托运方", ""),
        "件数": as_int(cargo.get("件数")),
        "总吨数": as_float(cargo.get("总吨数")),
        "装货港": cargo.get("装货港", ""),
        "卸货港": cargo.get("卸货港", ""),
    }


def generate_issue_no(entry: dict[str, Any]) -> str:
    existing = normalise(entry.get("签发号"))
    if existing:
        return existing
    base = f"M{as_int(entry.get('id'))}"
    used = {normalise(row.get("签发号")) for row in store.rows("manifest")}
    candidate = base
    suffix = 1
    while candidate in used:
        suffix += 1
        candidate = f"{base}-{suffix}"
    return candidate


def lock_original(entry: dict[str, Any], cargo_rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """第一次签发时锁定原件：货票和件数从这里开始不再跟随货物状态变化。"""
    tickets = [
        normalise_ticket(cargo, index)
        for index, cargo in enumerate(sorted(cargo_rows, key=lambda row: as_int(row.get("id"))))
    ]
    total_pieces = sum(ticket["件数"] for ticket in tickets)
    total_tonnage = round(sum(ticket["总吨数"] for ticket in tickets), 3)

    issue_no = generate_issue_no(entry)
    entry["签发号"] = issue_no
    entry["靠港编号"] = normalise(entry.get("靠港编号")) or derive_port_call_ref(entry.get("航次编号"))
    entry["签发时间"] = normalise(entry.get("签发时间")) or now_iso()

    snapshot = {
        "版本": 1,
        "签发号": issue_no,
        "舱单编号": as_int(entry.get("id")),
        "航次编号": normalise(entry.get("航次编号")),
        "靠港编号": normalise(entry.get("靠港编号")),
        "签发时间": entry["签发时间"],
        "件数合计": total_pieces,
        "吨位合计": total_tonnage,
        "货票": tickets,
    }
    entry["原件快照"] = snapshot
    entry["件数合计"] = str(total_pieces)
    entry["吨位合计"] = str(total_tonnage)
    if tickets:
        entry["货物清单"] = "；".join(
            f"{ticket['货票号']}票{ticket['件数']}件" for ticket in tickets
        )
    return snapshot


def snapshot_of(entry: dict[str, Any]) -> dict[str, Any] | None:
    snapshot = entry.get("原件快照")
    return snapshot if isinstance(snapshot, dict) else None


def _ticket_for_cargo(snapshot: dict[str, Any] | None, cargo_id: int) -> dict[str, Any] | None:
    for ticket in (snapshot or {}).get("货票", []):
        if as_int(ticket.get("货物编号")) == cargo_id:
            return ticket
    return None


def ensure_discharge_voucher(cargo: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """按“签发舱单 + 货票”幂等生成补卸凭据。

    返回 ``(凭据, 是否新建)``。同一票卸货即使动作重试，也只保留一张
    可核销的补卸凭据。
    """
    manifest = find_issued_manifest_for_voyage(cargo.get("装载航次"))
    if manifest is None:
        return None, False

    cargo_id = as_int(cargo.get("id"))
    for voucher in vouchers_for_manifest(as_int(manifest.get("id"))):
        if as_int(voucher.get("货物编号")) == cargo_id:
            cargo["补卸凭据号"] = voucher.get("凭据号", "")
            cargo["关联签发号"] = voucher.get("签发号", "")
            cargo["交接状态"] = voucher.get("status", "待核销")
            return voucher, False

    snapshot = snapshot_of(manifest)
    ticket = _ticket_for_cargo(snapshot, cargo_id)
    if ticket is None:
        # 该票不在签发原件的货票清单内：不能挂到这张原件下，
        # 否则原件件数会被后来的货票污染。
        return None, False
    label = normalise(ticket.get("货票号"))
    issue_no = normalise(manifest.get("签发号")) or f"M{manifest.get('id')}"
    port_ref = (
        normalise((snapshot or {}).get("靠港编号"))
        or normalise(manifest.get("靠港编号"))
        or normalise(cargo.get("靠港编号"))
    )

    base_no = f"BD-{issue_no}-{label}"
    used_numbers = {normalise(row.get("凭据号")) for row in store.rows(VOUCHER_MODULE)}
    voucher_no = base_no
    if voucher_no in used_numbers:
        voucher_no = f"{base_no}-{cargo_id}"

    original_pieces = as_int(ticket.get("件数"))
    voucher = {
        "id": next_id(VOUCHER_MODULE),
        "status": "待核销",
        "pending": True,
        "abnormal": False,
        "凭据号": voucher_no,
        "签发号": issue_no,
        "舱单编号": as_int(manifest.get("id")),
        "航次编号": normalise(manifest.get("航次编号")),
        "靠港编号": port_ref,
        "货物编号": cargo_id,
        "货票号": label,
        "件数": as_int(cargo.get("件数")),
        "原件件数": original_pieces,
        "卸货确认时间": now_iso(),
        "核销时间": "",
        "核销人员": "",
        "备注说明": f"{issue_no} 原件签发后确认卸货，生成补卸凭据",
    }
    store.rows(VOUCHER_MODULE).append(voucher)

    cargo["补卸凭据号"] = voucher_no
    cargo["关联签发号"] = issue_no
    cargo["交接状态"] = "待核销"
    return voucher, True


def board_for_issue(issue_no: str) -> dict[str, Any] | None:
    """汇总一张已签发原件当前的补卸/交接状态，供页面核对。"""
    manifest = find_manifest_by_issue(issue_no)
    if manifest is None:
        return None
    snapshot = snapshot_of(manifest)
    if snapshot is None:
        return None

    vouchers = {
        as_int(voucher.get("货物编号")): voucher
        for voucher in vouchers_for_manifest(as_int(manifest.get("id")))
    }

    tickets: list[dict[str, Any]] = []
    for ticket in snapshot.get("货票", []):
        cargo_id = as_int(ticket.get("货物编号"))
        voucher = vouchers.get(cargo_id)
        status = normalise(voucher.get("status")) if voucher else ""
        if voucher is None:
            state = "待理货回执"
        elif status == "已核销":
            state = "已交接"
        else:
            state = "可交付"
        tickets.append({
            "货票号": normalise(ticket.get("货票号")),
            "货物编号": cargo_id,
            "货物品名": ticket.get("货物品名", ""),
            "托运方": ticket.get("托运方", ""),
            "件数": as_int(ticket.get("件数")),
            "卸货港": ticket.get("卸货港", ""),
            "补卸凭据号": normalise(voucher.get("凭据号")) if voucher else "",
            "凭据状态": status,
            "卸货确认时间": normalise(voucher.get("卸货确认时间")) if voucher else "",
            "交接结论": state,
            "可交付": state == "可交付",
            "已交接": state == "已交接",
        })

    deliverable = [ticket for ticket in tickets if ticket["可交付"]]
    handed = [ticket for ticket in tickets if ticket["已交接"]]
    pending = [ticket for ticket in tickets if ticket["交接结论"] == "待理货回执"]

    def labels(items: list[dict[str, Any]]) -> str:
        return "、".join(f"{item['货票号']}票 {item['件数']}件" for item in items)

    parts: list[str] = []
    if deliverable and pending:
        parts.append(
            f"本次可先交付 {labels(deliverable)}；{labels(pending)}仍在等理货回执，"
            "本次理货尚未齐套。"
        )
    elif deliverable:
        parts.append(f"本次理货已齐套，可交付 {labels(deliverable)}。")
    elif pending and handed:
        parts.append(
            f"本次已交接 {labels(handed)}；{labels(pending)}仍在等理货回执，"
            "本次理货尚未齐套，暂不再有可交付货票。"
        )
    elif pending:
        parts.append(f"暂无可交付货票：{labels(pending)}仍在等理货回执，请等本次理货齐套后再交接。")
    else:
        parts.append("本原件下的补卸凭据均已完成交接核销。")

    original_pieces = as_int(snapshot.get("件数合计"))
    parts.append(
        f"原件 {snapshot.get('签发号')} 始终为 {original_pieces} 件，"
        "与签发时一致，不因后续补卸或交接改变。"
    )
    if pending:
        next_step = (
            f"继续原申请：保留 {snapshot.get('签发号')} 原件；"
            f"{labels(pending)}的理货回执确认卸货后，系统会在同一原件下生成补卸凭据，"
            "再回货物登记做交接核销，无需重新签发舱单或重复下载。"
        )
    elif deliverable:
        next_step = "继续原申请：逐票选择本原件的补卸凭据完成交接核销。"
    else:
        next_step = "本原件对应货票已完成交接，无需继续申请。"

    return {
        "签发号": snapshot.get("签发号"),
        "舱单编号": snapshot.get("舱单编号"),
        "航次编号": snapshot.get("航次编号"),
        "靠港编号": snapshot.get("靠港编号"),
        "签发时间": snapshot.get("签发时间"),
        "件数合计": original_pieces,
        "吨位合计": snapshot.get("吨位合计", 0),
        "货票": tickets,
        "可交付货票": deliverable,
        "待理货货票": pending,
        "已交接货票": handed,
        "理货齐套": not pending,
        "可交付件数": sum(item["件数"] for item in deliverable),
        "待理货件数": sum(item["件数"] for item in pending),
        "message": "".join(parts),
        "next_step": next_step,
        "same_port_call_guard": (
            f"只接受签发号 {snapshot.get('签发号')}、航次 {snapshot.get('航次编号')}、"
            f"靠港 {snapshot.get('靠港编号')} 的补卸凭据；其它航次的卸货凭据不能核销本次交接。"
        ),
    }


def verify_handover(voucher_no: str, issue_no: str, operator: str = "") -> tuple[dict[str, Any] | None, str]:
    """把一张补卸凭据核销到指定的已签发原件上。"""
    manifest = find_manifest_by_issue(issue_no)
    if manifest is None:
        return None, f"核销失败：签发号 {normalise(issue_no) or '（空）'} 不存在"

    display_issue = normalise(issue_no)
    voucher = find_voucher(voucher_no)
    if voucher is None:
        return None, f"核销失败：补卸凭据 {normalise(voucher_no) or '（空）'} 不存在"

    if (
        as_int(voucher.get("舱单编号")) != as_int(manifest.get("id"))
        or normalise(voucher.get("签发号")) != display_issue
    ):
        return None, (
            f"核销失败：补卸凭据 {voucher.get('凭据号')} 属于签发号 "
            f"{voucher.get('签发号')} 的舱单，不能用于 {display_issue} 原件的交接"
        )

    if (
        normalise(voucher.get("航次编号")) != normalise(manifest.get("航次编号"))
        or normalise(voucher.get("靠港编号")) != normalise(manifest.get("靠港编号"))
    ):
        return None, (
            f"核销失败：补卸凭据 {voucher.get('凭据号')} 不是本次靠港"
            f"（{manifest.get('靠港编号')}）的卸货凭据，不能核销本次交接"
        )

    snapshot = snapshot_of(manifest)
    ticket = _ticket_for_cargo(snapshot, as_int(voucher.get("货物编号")))
    if ticket is None:
        return None, (
            f"核销失败：货票 {voucher.get('货票号')} 不在 {display_issue} 原件的签发清单内，"
            "不能用来核销本原件"
        )

    if normalise(voucher.get("status")) == "已核销":
        return None, (
            f"核销失败：补卸凭据 {voucher.get('凭据号')} 已于 "
            f"{voucher.get('核销时间') or '此前'}核销；同一票卸货只有一份可核销凭据"
        )

    voucher["status"] = "已核销"
    voucher["pending"] = False
    voucher["核销时间"] = now_iso()
    voucher["核销人员"] = normalise(operator) or "货物登记交接员"

    cargo = store.find("cargo", as_int(voucher.get("货物编号")))
    if cargo is not None:
        cargo["补卸凭据号"] = voucher.get("凭据号", "")
        cargo["关联签发号"] = voucher.get("签发号", "")
        cargo["交接状态"] = "已核销"

    handover = {
        "id": next_id(HANDOVER_MODULE),
        "status": "已核销",
        "pending": False,
        "abnormal": False,
        "交接单号": f"JJ-{display_issue}-{voucher.get('货票号')}-{next_id(HANDOVER_MODULE)}",
        "凭据号": voucher.get("凭据号"),
        "签发号": display_issue,
        "舱单编号": as_int(manifest.get("id")),
        "航次编号": normalise(manifest.get("航次编号")),
        "靠港编号": normalise(manifest.get("靠港编号")),
        "货物编号": as_int(voucher.get("货物编号")),
        "货票号": normalise(voucher.get("货票号")),
        "件数": as_int(voucher.get("件数")),
        "核销时间": voucher["核销时间"],
        "核销人员": voucher["核销人员"],
        "备注说明": "按已签发原件核销补卸凭据",
    }
    store.rows(HANDOVER_MODULE).append(handover)

    board = board_for_issue(display_issue) or {}
    return {
        "voucher": voucher,
        "handover": handover,
        "board": board,
    }, (
        f"交接核销成功：{handover['货票号']}票 {handover['件数']}件，"
        f"凭据 {handover['凭据号']} 已核销。{board.get('message', '')}"
    )


def original_csv_bytes(issue_no: str) -> bytes | None:
    """按签发快照生成原件 CSV，多次导出字节完全一致。"""
    manifest = find_manifest_by_issue(issue_no)
    if manifest is None:
        return None
    snapshot = snapshot_of(manifest)
    if snapshot is None:
        return None

    columns = [
        "签发号", "舱单编号", "航次编号", "靠港编号", "签发时间",
        "货票号", "货物编号", "货物品名", "托运方", "件数", "总吨数", "装货港", "卸货港",
    ]
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(columns)
    for ticket in sorted(
        snapshot.get("货票", []),
        key=lambda row: (normalise(row.get("货票号")), as_int(row.get("货物编号"))),
    ):
        writer.writerow([
            snapshot.get("签发号", ""),
            snapshot.get("舱单编号", ""),
            snapshot.get("航次编号", ""),
            snapshot.get("靠港编号", ""),
            snapshot.get("签发时间", ""),
            ticket.get("货票号", ""),
            ticket.get("货物编号", ""),
            ticket.get("货物品名", ""),
            ticket.get("托运方", ""),
            ticket.get("件数", 0),
            ticket.get("总吨数", 0),
            ticket.get("装货港", ""),
            ticket.get("卸货港", ""),
        ])
    writer.writerow([
        snapshot.get("签发号", ""), snapshot.get("舱单编号", ""), snapshot.get("航次编号", ""),
        snapshot.get("靠港编号", ""), "合计", "", "", "", "",
        snapshot.get("件数合计", 0), snapshot.get("吨位合计", 0), "", "",
    ])
    return output.getvalue().encode("utf-8")


def csv_etag(data: bytes) -> str:
    return '"' + hashlib.sha256(data).hexdigest() + '"'


_RANGE_PATTERN = re.compile(r"^bytes=(\d*)-(\d*)$")


def resolve_range(range_header: str | None, size: int) -> tuple[int, int] | None | str:
    """解析单段 Range；返回 (start, end)、None（无范围）或 ``"invalid"``。"""
    if not range_header:
        return None
    match = _RANGE_PATTERN.match(range_header.strip())
    if match is None or "," in range_header:
        return "invalid"
    start_text, end_text = match.groups()
    if not start_text and not end_text:
        return "invalid"
    if not start_text:
        length = as_int(end_text)
        if length <= 0:
            return "invalid"
        start = max(size - length, 0)
        end = size - 1
    else:
        start = as_int(start_text)
        end = as_int(end_text, size - 1) if end_text else size - 1
    if start >= size or start > end:
        return "invalid"
    return start, min(end, size - 1)
