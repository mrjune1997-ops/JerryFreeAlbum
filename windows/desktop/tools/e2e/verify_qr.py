"""验证扫码配对链路：二维码载荷 -> 字段合规 -> 局域网真实 IP 配对 -> 拉 manifest。

这个脚本的价值在于**走局域网真实 IP**，而不是 127.0.0.1。
localhost 通了不代表手机能连 —— 绑定地址、防火墙、二维码取址三者
任何一处有问题，只有走真实 IP 才能暴露。

用法：
    python desktop\\tools\\e2e\\verify_qr.py
"""
import ipaddress
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

EXE = os.environ.get(
    "JFA_EXE", r"G:\画册\windows\dist\JerryFreeAlbum\JerryFreeAlbum.exe")
DATA = os.environ.get("JFA_E2E_DATA", r"G:\画册\windows\build\_e2e_v15")
PORT = 8781
BASE = "http://127.0.0.1:%d" % PORT


def req(method, path, body=None, token=None, base=None):
    url = base + path
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=25) as resp:
            payload = resp.read()
            return resp.status, (json.loads(payload.decode("utf-8")) if payload else None)
    except urllib.error.HTTPError as e:
        e.read()
        return e.code, None


env = dict(os.environ)
env["FREE_ALBUM_PORT"] = str(PORT)
env["FREE_ALBUM_DATA"] = DATA
proc = subprocess.Popen([EXE], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
fails = []
print("=" * 66)
print("扫码链路验证（走局域网真实 IP）")
try:
    h = None
    for _ in range(120):
        time.sleep(0.5)
        try:
            c, h = req("GET", "/api/health", base=BASE)
            if c == 200 and h and h.get("ok"):
                break
        except Exception:
            pass
    if not h:
        print("!! 启动失败")
        sys.exit(1)
    print("1) 服务就绪 version=%s" % h.get("version"))

    c, st = req("POST", "/api/desktop/sync/start", base=BASE)
    print("2) 同步服务 ok=%s port=%s" % (st.get("ok"), st.get("port")))

    payload = st.get("payload")
    if isinstance(payload, str):
        payload = json.loads(payload)
    print("3) 二维码载荷（App 扫到的原文）")
    print("   " + json.dumps(payload, ensure_ascii=False))
    host, port2, tok, name = payload["h"], payload["p"], payload["t"], payload.get("n")
    print("   v=%s h=%s p=%s t=%s... n=%s" % (
        payload.get("v"), host, port2, str(tok)[:8], name))

    print("4) 载荷合规（对应 App 的 NetworkGuard）")
    checks = []
    checks.append(("v == 1", payload.get("v") == 1))
    ip = ipaddress.ip_address(host)
    checks.append(("h 属私有/回环/链路本地", ip.is_private or ip.is_loopback or ip.is_link_local))
    checks.append(("端口 1024-65535", 1024 <= port2 <= 65535))
    checks.append(("令牌非空", bool(tok)))
    for label, ok in checks:
        print("   %-26s: %s" % (label, ok))
        if not ok:
            fails.append(label)

    print("5) 用载荷里的 IP 真访问 /ping（不是 localhost）")
    lb = "http://%s:%d" % (host, port2)
    c, ping = req("GET", "/ping", base=lb)
    print("   %s/ping -> %s %s" % (lb, c, json.dumps(ping, ensure_ascii=False)))
    if c != 200 or not ping or ping.get("service") != "free-album-sync":
        fails.append("局域网 /ping 失败")
    if ip.is_loopback:
        fails.append("取到的是回环地址，手机连不上")

    print("6) 用载荷令牌配对")
    c, pair = req("POST", "/api/mobile/pair",
                  {"token": tok, "device_id": "qr-e2e", "device_name": "扫码测试"},
                  base=lb)
    dt = (pair or {}).get("device_token")
    print("   HTTP %s device_token=%s server.version=%s" % (
        c, (dt or "")[:6] + "...", ((pair or {}).get("server") or {}).get("version")))
    if c != 200 or not dt:
        fails.append("配对失败")

    print("7) 带令牌拉 manifest")
    c, mf = req("GET", "/api/mobile/manifest", token=dt, base=lb)
    n = len((mf or {}).get("albums") or [])
    print("   HTTP %s 画册数=%d" % (c, n))
    if c != 200:
        fails.append("manifest 失败")
    if mf and mf.get("albums"):
        a = mf["albums"][0]
        print("   首本 id=%s name=%s pack.available=%s" % (
            a.get("id"), a.get("name"), (a.get("pack") or {}).get("available")))
        if "pack" not in a:
            fails.append("manifest 缺 pack")

    print("8) 二维码 SVG")
    svg = st.get("qr_svg") or ""
    has = "<svg" in svg
    print("   长度=%d 字节  含<svg>=%s" % (len(svg), has))
    if not has or len(svg) < 500:
        fails.append("二维码 SVG 异常")

    print("9) 会话有效期与取码")
    c, qr = req("POST", "/api/desktop/sync/qr", base=BASE)
    print("   expires_at = %s" % qr.get("expires_at"))
    c, qr2 = req("POST", "/api/desktop/sync/qr", base=BASE)
    same = qr.get("pair_token") == qr2.get("pair_token")
    print("   连取两次 token 相同: %s" % same)

    req("POST", "/api/desktop/sync/stop", base=BASE)
finally:
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except Exception:
        proc.kill()

print("=" * 66)
if fails:
    print("FAILED:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("全部通过")
