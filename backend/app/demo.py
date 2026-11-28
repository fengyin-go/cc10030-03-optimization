"""演示场景初始化：把 M7 原件推进到“已签发、B 票已补报卸货、A 票等理货”的现场。

这里复用真实业务逻辑，避免另写一份快照或凭据数据。重复导入是幂等的。
"""
from __future__ import annotations

from app.services.manifest_issue import ensure_discharge_voucher, lock_original, snapshot_of
from app.store import store

DEMO_ISSUE_NO = "M7"


def seed_demo_scenario() -> None:
    manifest = None
    for row in store.rows("manifest"):
        if row.get("签发号") == DEMO_ISSUE_NO:
            manifest = row
            break
    if manifest is None:
        return

    if snapshot_of(manifest) is None:
        cargo_rows = [
            row for row in store.rows("cargo")
            if str(row.get("装载航次", "")) == str(manifest.get("航次编号", ""))
        ]
        lock_original(manifest, cargo_rows)
    manifest["status"] = "已签发"
    manifest["pending"] = False
    manifest["件数合计"] = str((snapshot_of(manifest) or {}).get("件数合计", manifest.get("件数合计", "")))

    # B 票已经补报并确认卸货，先在原件下生成补卸凭据；A 票仍等理货回执
    for cargo in store.rows("cargo"):
        if str(cargo.get("装载航次", "")) != str(manifest.get("航次编号", "")):
            continue
        if str(cargo.get("货票号", "")) != "B":
            continue
        cargo["status"] = "已卸货"
        cargo["pending"] = False
        ensure_discharge_voucher(cargo)
