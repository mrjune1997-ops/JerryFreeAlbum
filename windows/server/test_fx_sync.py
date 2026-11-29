import json
from server import fx_api
from server.fx_parser import FxError, FxRow, FxSnapshot


def sample_snapshot():
    return FxSnapshot(
        rows=[FxRow(name="美元", cash_buy=720.5, note_buy=720.5, cash_sell=723.1,
                    note_sell=723.1, mid=721.8, date="2026/11/27", time="09:30:00")],
        fetched_at="2026/11/27 09:30:00", elapsed_ms=21,
    )


def test_refresh_writes_shared_snapshot_atomically(tmp_path, monkeypatch):
    target = tmp_path / "data" / "fx_latest.json"
    monkeypatch.setattr(fx_api, "LATEST_JSON", target)
    monkeypatch.setattr(fx_api, "fetch_boc_rates", sample_snapshot)

    result = fx_api.refresh()
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert json.loads(result.body)["ok"] is True
    assert payload["ok"] is True
    assert payload["fetched_at"] == "2026/11/27 09:30:00"
    assert payload["rows"][0]["cash_buy"] == 720.5
    assert not list(target.parent.glob("*.tmp"))


def test_failed_refresh_keeps_previous_snapshot(tmp_path, monkeypatch):
    target = tmp_path / "fx_latest.json"
    previous = {"ok": True, "fetched_at": "old", "rows": [{"name": "美元", "cash_buy": 650}]}
    target.write_text(json.dumps(previous), encoding="utf-8")
    monkeypatch.setattr(fx_api, "LATEST_JSON", target)

    def fail():
        raise FxError("NETWORK", "offline", "test")

    monkeypatch.setattr(fx_api, "fetch_boc_rates", fail)
    result = fx_api.refresh()
    assert result.status_code == 502
    assert json.loads(target.read_text(encoding="utf-8")) == previous


def test_snapshot_write_failure_does_not_report_success(tmp_path, monkeypatch):
    target = tmp_path / "is-a-directory"
    target.mkdir()
    monkeypatch.setattr(fx_api, "LATEST_JSON", target)
    monkeypatch.setattr(fx_api, "fetch_boc_rates", sample_snapshot)

    result = fx_api.refresh()
    payload = json.loads(result.body)
    assert result.status_code == 500
    assert payload["error"]["code"] == "SNAPSHOT_WRITE_FAILED"
