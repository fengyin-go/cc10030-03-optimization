"""已签发舱单原件与补卸凭据的业务约束测试。

覆盖：原件快照不随货票状态变化、断点续传逐字节一致、补卸凭据幂等、
交接核销必须命中同一签发号/航次/靠港、原件始终是签发时的件数。
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.services.cargo import CargoService
from app.services.manifest_issue import verify_handover
from app.services.vessel import VesselService
from app.services.voyage import VoyageService
from app.store import store

client = TestClient(app)


def _post(path: str, action: str, remark: str | None = None):
    return client.post(path, json={"action": action, "remark": remark})


def _build_issued_manifest(
    *,
    vessel_name: str,
    issue_no: str,
    port_ref: str,
    tickets: list[tuple[str, int]],
) -> tuple[int, list[int]]:
    """搭一个已签发舱单：每条货票一票货，签发号与靠港显式指定。"""
    vessel_svc = VesselService()
    vessel, msg = vessel_svc.create_entry({"船名": vessel_name, "总吨位": "1000", "载重吨": "90000"})
    assert vessel is not None, msg
    vessel_svc.run_action(vessel["id"], "确认档案")

    voyage_svc = VoyageService()
    voyage, msg = voyage_svc.create_entry({
        "船舶编号": vessel["id"], "航线编号": 3, "计划离港": "2026-12-05",
    })
    assert voyage is not None, msg

    cargo_svc = CargoService()
    cargo_ids: list[int] = []
    for label, pieces in tickets:
        cargo, msg = cargo_svc.create_entry({
            "货物品名": f"{label}票货物",
            "托运方": "测试托运方",
            "件数": str(pieces),
            "总吨数": "1",
            "装载航次": str(voyage["id"]),
            "货票号": label,
        })
        assert cargo is not None, msg
        cargo_svc.run_action(cargo["id"], "确认装载")
        cargo_ids.append(cargo["id"])

    manifest = store.rows("manifest")
    entry, msg = client.post("/api/manifest", json={"values": {
        "航次编号": str(voyage["id"]),
        "货物清单": "；".join(f"{label}票{pieces}件" for label, pieces in tickets),
        "托运方汇总": "测试托运方",
        "签发号": issue_no,
        "靠港编号": port_ref,
    }}).json(), ""
    assert entry["ok"], msg
    manifest_id = entry["entry"]["id"]
    signed = _post(f"/api/manifest/{manifest_id}/actions", "签发舱单").json()
    assert signed["ok"], signed
    return manifest_id, cargo_ids


def test_issue_freezes_original_pieces_and_export_is_stable():
    manifest_id, cargo_ids = _build_issued_manifest(
        vessel_name="原件快照船A", issue_no="T-ORIG-1", port_ref="PC-A", tickets=[("A", 4), ("B", 6)],
    )
    manifest = store.find("manifest", manifest_id)
    assert manifest["原件快照"]["件数合计"] == 10
    assert manifest["件数合计"] == "10"

    first = client.get("/api/manifest/issue/T-ORIG-1/original")
    assert first.status_code == 200

    # 后来确认卸货 + 生成补卸凭据，不应改动原件
    for cargo_id in cargo_ids:
        _post(f"/api/cargo/{cargo_id}/actions", "确认卸货")
    second = client.get("/api/manifest/issue/T-ORIG-1/original")
    assert second.content == first.content
    assert second.headers["ETag"] == first.headers["ETag"]

    # 清单导出里的件数合计也不应被后续卸货改写
    listing = client.get("/api/manifest").json()["items"]
    row = next(item for item in listing if item["id"] == manifest_id)
    assert row["件数合计"] == "10"


def test_interrupted_download_resumes_to_identical_bytes():
    _build_issued_manifest(
        vessel_name="断点续传船B", issue_no="T-RESUME-1", port_ref="PC-B", tickets=[("A", 4), ("B", 6)],
    )
    full = client.get("/api/manifest/issue/T-RESUME-1/original")
    assert full.status_code == 200
    etag = full.headers["ETag"]
    assert full.headers["Accept-Ranges"] == "bytes"

    head = client.get(
        "/api/manifest/issue/T-RESUME-1/original",
        headers={"Range": "bytes=0-31", "If-Range": etag},
    )
    assert head.status_code == 206
    assert head.headers["Content-Range"] == f"bytes 0-31/{len(full.content)}"

    tail = client.get(
        "/api/manifest/issue/T-RESUME-1/original",
        headers={"Range": "bytes=32-", "If-Range": etag},
    )
    assert tail.status_code == 206
    assert head.content + tail.content == full.content

    # ETag 变化（换了签发号）时，客户端不能把旧片段拼到新文件上
    stale = client.get(
        "/api/manifest/issue/T-RESUME-1/original",
        headers={"Range": "bytes=32-", "If-Range": '"stale-etag"'},
    )
    assert stale.status_code == 200
    assert stale.content == full.content

    invalid = client.get(
        "/api/manifest/issue/T-RESUME-1/original", headers={"Range": "bytes=999999-"},
    )
    assert invalid.status_code == 416
    assert invalid.headers["Content-Range"] == f"bytes */{len(full.content)}"


def test_discharge_voucher_is_idempotent_per_ticket():
    manifest_id, cargo_ids = _build_issued_manifest(
        vessel_name="补卸幂等船C", issue_no="T-VOUCH-1", port_ref="PC-C", tickets=[("A", 4), ("B", 6)],
    )
    b_cargo = cargo_ids[1]

    first = _post(f"/api/cargo/{b_cargo}/actions", "确认卸货").json()
    assert first["ok"], first
    second = _post(f"/api/cargo/{b_cargo}/actions", "确认卸货").json()
    assert second["ok"], second

    vouchers = [
        row for row in store.rows("discharge_voucher")
        if row["舱单编号"] == manifest_id
    ]
    assert len(vouchers) == 1, "同一票卸货重试只应有一份补卸凭据"
    assert vouchers[0]["凭据号"] == f"BD-T-VOUCH-1-B"
    assert "未重复生成" in second["message"]

    board = client.get("/api/manifest/issue/T-VOUCH-1").json()
    b_ticket = next(item for item in board["货票"] if item["货票号"] == "B")
    a_ticket = next(item for item in board["货票"] if item["货票号"] == "A")
    assert b_ticket["可交付"] is True
    assert a_ticket["交接结论"] == "待理货回执"
    assert board["理货齐套"] is False
    assert board["件数合计"] == 10


def test_handover_works_for_b_while_a_still_waiting():
    manifest_id, cargo_ids = _build_issued_manifest(
        vessel_name="交接放行船D", issue_no="T-HAND-1", port_ref="PC-D", tickets=[("A", 4), ("B", 6)],
    )
    _post(f"/api/cargo/{cargo_ids[1]}/actions", "确认卸货")

    handover = _post(
        f"/api/cargo/{cargo_ids[1]}/actions",
        "交接核销",
        "签发号=T-HAND-1 凭据号=BD-T-HAND-1-B",
    ).json()
    assert handover["ok"], handover
    assert "交接核销成功" in handover["message"]

    board = client.get("/api/manifest/issue/T-HAND-1").json()
    b_ticket = next(item for item in board["货票"] if item["货票号"] == "B")
    a_ticket = next(item for item in board["货票"] if item["货票号"] == "A")
    assert b_ticket["已交接"] is True
    assert a_ticket["交接结论"] == "待理货回执"
    assert board["理货齐套"] is False
    assert "A票 4件仍在等理货回执" in board["message"]

    # 再核销一次：同一票卸货只有一份可核销凭据
    again = _post(
        f"/api/cargo/{cargo_ids[1]}/actions",
        "交接核销",
        "签发号=T-HAND-1 凭据号=BD-T-HAND-1-B",
    ).json()
    assert again["ok"] is False
    assert "已" in again["message"] and "核销" in again["message"]

    # 原件在交接前后都保持 10 件
    assert store.find("manifest", manifest_id)["件数合计"] == "10"
    assert client.get("/api/manifest/issue/T-HAND-1").json()["件数合计"] == 10


def test_other_voyage_voucher_cannot_settle_this_issue():
    _build_issued_manifest(
        vessel_name="跨航次船E", issue_no="T-PORT-1", port_ref="PC-E1", tickets=[("A", 4), ("B", 6)],
    )
    other_manifest, other_cargo_ids = _build_issued_manifest(
        vessel_name="跨航次船F", issue_no="T-PORT-2", port_ref="PC-E2", tickets=[("A", 5), ("B", 7)],
    )
    _post(f"/api/cargo/{other_cargo_ids[1]}/actions", "确认卸货")
    other_voucher = next(
        row["凭据号"] for row in store.rows("discharge_voucher")
        if row["舱单编号"] == other_manifest and row["货票号"] == "B"
    )
    assert other_voucher

    result, message = verify_handover(other_voucher, "T-PORT-1")
    assert result is None
    assert "不能用于" in message or "不能核销" in message

    # 另一航次的凭据不能被拿来核销本原件，本原件仍是 10 件
    board = client.get("/api/manifest/issue/T-PORT-1").json()
    assert board["件数合计"] == 10
    assert all(ticket["已交接"] is False for ticket in board["货票"])


def test_off_manifest_cargo_does_not_get_voucher_under_original():
    manifest_id, cargo_ids = _build_issued_manifest(
        vessel_name="清单外货票船G", issue_no="T-EXTRA-1", port_ref="PC-G", tickets=[("A", 4)],
    )
    cargo_svc = CargoService()
    extra, message = cargo_svc.create_entry({
        "货物品名": "后补货",
        "托运方": "测试托运方",
        "件数": "9",
        "总吨数": "1",
        "装载航次": store.find("manifest", manifest_id)["航次编号"],
        "货票号": "C",
    })
    assert extra is not None, message
    cargo_svc.run_action(extra["id"], "确认装载")

    result, message = cargo_svc.run_action(extra["id"], "确认卸货")
    assert result is not None
    assert "不在签发原件" in message
    assert not [row for row in store.rows("discharge_voucher") if row["货物编号"] == extra["id"]]
    assert store.find("manifest", manifest_id)["件数合计"] == "4"
    assert client.get("/api/manifest/issue/T-EXTRA-1").json()["件数合计"] == 4


def test_actions_with_remark_do_not_break_other_services():
    """所有服务的动作接口都能接收备注参数，不会因签名不一致报错。"""
    vessel_svc = VesselService()
    vessel, msg = vessel_svc.create_entry({"船名": "备注参数船H", "总吨位": "100", "载重吨": "5000"})
    assert vessel is not None, msg
    entry, message = vessel_svc.run_action(vessel["id"], "确认档案", "现场核对无误")
    assert entry is not None, message
    assert entry["status"] == "已确认"


def test_demo_m7_board_matches_scene():
    board = client.get("/api/manifest/issue/M7").json()
    assert board["件数合计"] == 10
    assert board["理货齐套"] is False
    states = {ticket["货票号"]: ticket["交接结论"] for ticket in board["货票"]}
    assert states == {"A": "待理货回执", "B": "可交付"}
    assert "本次可先交付 B票 6件" in board["message"]
    assert "A票 4件仍在等理货回执" in board["message"]
    assert "M7" in board["next_step"]
