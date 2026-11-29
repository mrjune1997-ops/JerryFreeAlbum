"""同步服务与配对安全的测试。

这里防的是三类"窗口开着没人管，出事后才发现"的问题：

1. 同步服务把主服务的能力一起搬到了局域网（改价、删产品、打包）；
2. 配对码能从局域网随便生成，等于任何人可以自己给自己发钥匙；
3. /session 把长期设备令牌明文交给同一 WiFi 下的任何人。

这些都不是功能问题 —— 功能全对的时候，它们照样全错。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

import server.sync_server as sync_mod
from server import db as db_mod
from server import desktop_api
from server import images as images_mod
from server import mobile_api
from server.fx_api import route_paths


def _app_paths(app) -> list[str]:
    """展开惰性 included router —— 直接遍历 .path 会 AttributeError。"""
    out, stack = [], list(app.routes)
    while stack:
        r = stack.pop()
        p = getattr(r, "path", None)
        if isinstance(p, str):
            out.append(p)
        inner = getattr(r, "original_router", None) or getattr(r, "router", None)
        if inner is not None and getattr(inner, "routes", None):
            stack.extend(inner.routes)
        elif getattr(r, "routes", None):
            stack.extend(r.routes)
    return out


def _find_endpoint(app, path):
    stack = list(app.routes)
    while stack:
        r = stack.pop()
        if getattr(r, "path", None) == path and hasattr(r, "endpoint"):
            return r.endpoint
        inner = getattr(r, "original_router", None) or getattr(r, "router", None)
        if inner is not None and getattr(inner, "routes", None):
            stack.extend(inner.routes)
        elif getattr(r, "routes", None):
            stack.extend(r.routes)
    return None


# ==================== 同步服务的路由边界 ====================

def test_sync_app_only_has_mobile_and_probe():
    """
    同步服务只该认识手机端接口和探活页。
    任何一个业务接口被 include 进来，都会在局域网留下写权限敞口。
    """
    app = sync_mod.build_app()
    paths = _app_paths(app)
    for p in paths:
        if p in ("/", "/ping", "/openapi.json"):
            continue
        assert p.startswith("/api/mobile/"), f"同步服务不应暴露 {p}"


def test_sync_app_has_no_docs():
    """不给外部开交互式文档 —— 那只会帮人更快找到能打的接口。"""
    app = sync_mod.build_app()
    assert app.docs_url is None
    assert app.redoc_url is None
    assert app.openapi_url is None


def test_sync_landing_says_what_it_is():
    app = sync_mod.build_app()
    # 不用 TestClient（要 httpx）：直接调端点函数，与项目其余测试一致
    data = json.loads(_find_endpoint(app, "/")().body)
    assert data["service"] == "free-album-sync"


# ==================== 二维码与配对载荷 ====================

def test_pair_payload_shape():
    p = sync_mod.pair_payload("tok123", 8899)
    assert p["v"] == 1
    assert p["t"] == "tok123"
    assert p["p"] == 8899
    assert p["h"] and isinstance(p["h"], str)
    assert p["n"]


def test_pair_payload_is_compact_json():
    """二维码容量有限，字段名一律单字母，且不能有缩进空白。"""
    text = json.dumps(sync_mod.pair_payload("t", 8899),
                      ensure_ascii=False, separators=(",", ":"))
    assert " " not in text
    assert len(text) < 200


def test_qr_svg_is_inline_and_sized():
    svg = sync_mod.qr_svg('{"v":1,"t":"abc"}', scale=4)
    assert svg.startswith("<svg")
    assert "<path" in svg
    assert 'width="' in svg


def test_qr_svg_degrades_without_segno(monkeypatch):
    """未装 segno 时返回空串，不能抛 —— 前端据此退化为文本配对码。"""
    import builtins
    real_import = builtins.__import__

    def fake(name, *a, **kw):
        if name == "segno":
            raise ImportError("simulated")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", fake)
    assert sync_mod.qr_svg("x") == ""


def test_lan_ip_is_an_address():
    ip = sync_mod.lan_ip()
    parts = ip.split(".")
    assert len(parts) == 4
    assert all(x.isdigit() and 0 <= int(x) <= 255 for x in parts)


def test_pick_port_returns_bindable():
    import socket
    p = sync_mod.pick_port(18000, 5)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", p))       # 能绑上说明确实空着


# ==================== 本机限制 ====================

class _FakeClient:
    def __init__(self, host):
        self.host = host


class _FakeRequest:
    def __init__(self, host):
        self.client = _FakeClient(host)


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db_mod, "DB_PATH_DEFAULT", tmp_path / "s.db")
    monkeypatch.setattr(images_mod, "IMAGES_DIR", tmp_path / "images")
    mobile_api._pair_sessions.clear()
    conn = db_mod.connect()
    try:
        with db_mod.transaction(conn):
            db_mod.create_album(conn, "册", "CNY", 0.0)
    finally:
        conn.close()
    return tmp_path


def test_session_open_local_only(isolated_db):
    """局域网来的请求不许生成配对码 —— 否则谁都能给自己发钥匙。"""
    r = mobile_api.session_open(request=_FakeRequest("192.168.0.55"))
    assert r.status_code == 403
    assert json.loads(r.body)["error"]["code"] == "LOCAL_ONLY"


def test_session_state_local_only(isolated_db):
    r = mobile_api.session_state(request=_FakeRequest("192.168.0.55"))
    assert r.status_code == 403


def test_revoke_local_only(isolated_db):
    r = mobile_api.revoke_device("dt_x", request=_FakeRequest("10.0.0.9"))
    assert r.status_code == 403


def test_local_requests_allowed(isolated_db):
    for host in ("127.0.0.1", "::1", "localhost"):
        r = mobile_api.session_open(request=_FakeRequest(host))
        assert isinstance(r, dict) and r["ok"], host


def test_direct_call_treated_as_local(isolated_db):
    """直接函数调用（测试/内部）不带 Request，按本机处理。"""
    assert mobile_api.session_open()["ok"]


def test_session_state_hides_tokens_from_lan(isolated_db):
    """
    最关键的一条：即使配对过设备，局域网也不能从 /session 拿到令牌。
    令牌是长期钥匙，泄露等于手机控制权交出。
    """
    tok = mobile_api.session_open()["pair_token"]
    got = mobile_api.pair({"token": tok, "device_id": "d1"})
    assert got["ok"]

    # 本机能查到，且确实带了令牌（方便撤销）
    local = mobile_api.session_state()
    assert any(d["token"] == got["device_token"] for d in local["devices"])

    # 局域网直接拒绝，连字段都看不到
    remote = mobile_api.session_state(request=_FakeRequest("192.168.0.7"))
    assert remote.status_code == 403


# ==================== 桌面端同步接口 ====================

def test_desktop_sync_state_not_running_by_default():
    st = desktop_api.sync_state()
    # 没点过「开启」就不该有监听
    assert st["running"] is False
    assert st["port"] == 0


def test_desktop_sync_qr_requires_running():
    r = desktop_api.sync_qr()
    assert r.status_code == 400
    assert json.loads(r.body)["error"]["code"] == "NOT_RUNNING"


def test_desktop_sync_start_stop_cycle(isolated_db):
    """启停一轮：起得来、地址对、停得掉、再起还是能起。"""
    st = desktop_api.sync_start()
    assert st["ok"] is True
    assert st["running"] is True
    assert st["port"] > 0
    assert st["url"].startswith("http://")
    assert st["pair_token"]
    assert st["qr_svg"].startswith("<svg")

    # 二维码里的端口必须与实际监听一致，否则手机连到空端口
    payload = json.loads(st["payload"])
    assert payload["p"] == st["port"]
    assert payload["t"] == st["pair_token"]

    stopped = desktop_api.sync_stop()
    assert stopped["running"] is False


def test_desktop_sync_qr_rotates_token(isolated_db):
    """每点一次「换一张」都该是新码，旧码随之作废。"""
    st = desktop_api.sync_start()
    t1 = st["pair_token"]
    st2 = desktop_api.sync_qr()
    assert st2["pair_token"] != t1
    desktop_api.sync_stop()


def test_paired_device_can_use_sync_server(isolated_db):
    """
    端到端：从桌面接口开同步 → 拿配对码 → 配对 →
    用真 HTTP 打同步服务的 /api/mobile/manifest，确认整条路是通的。
    """
    import urllib.error
    import urllib.request

    st = desktop_api.sync_start()
    assert st["running"]
    port = st["port"]
    try:
        # 配对（直连函数，等价于手机 POST /pair）
        got = mobile_api.pair({"token": st["pair_token"], "device_id": "e2e"})
        assert got["ok"]
        tok = got["device_token"]

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/mobile/manifest",
            headers={"Authorization": f"Bearer {tok}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read().decode("utf-8"))
        assert body["ok"] is True
        assert body["albums"][0]["name"] == "册"

        # 无令牌必须 401
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/mobile/manifest", timeout=5)
            raise AssertionError("无令牌竟然通过了")
        except urllib.error.HTTPError as e:
            assert e.code == 401
    finally:
        desktop_api.sync_stop()


def test_sync_server_does_not_expose_business_api(isolated_db):
    """真起服务，确认业务接口在同步端口上是 404，不是 200。"""
    import urllib.error
    import urllib.request

    st = desktop_api.sync_start()
    port = st["port"]
    try:
        for path in ("/api/albums", "/api/desktop/info", "/api/desktop/sync"):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=4)
                raise AssertionError(f"{path} 竟然可访问")
            except urllib.error.HTTPError as e:
                assert e.code == 404, path
    finally:
        desktop_api.sync_stop()
