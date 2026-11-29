"""端到端验证手机端报价单全流程（自带 exe 启停）。

数据必须来自官方种子 desktop/tools/e2e/seed.py —— 不要手写 SQL：
手写 SQL 能造出接口造不出的状态（价格字段与型号不一致等），
验出来的界面没有意义。

准备数据：
    set FREE_ALBUM_DATA=G:\\画册\\windows\\build\\_e2e_v15
    python desktop\\tools\\e2e\\seed.py

然后：
    python desktop\\tools\\e2e\\e2e_quote.py
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

EXE = os.environ.get(
    "JFA_EXE", r"G:\画册\windows\dist\JerryFreeAlbum\JerryFreeAlbum.exe")
DATA = os.environ.get("JFA_E2E_DATA", r"G:\画册\windows\build\_e2e_v15")
PORT = 8751


def req(method, path, body=None, token=None, raw=False, base=None):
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
            if raw:
                return resp.status, payload
            return resp.status, json.loads(payload.decode("utf-8")) if payload else None
    except urllib.error.HTTPError as e:
        payload = e.read()
        if raw:
            return e.code, payload
        try:
            return e.code, json.loads(payload.decode("utf-8"))
        except Exception:
            return e.code, payload[:300]


def wait_health(base, timeout=60):
    for _ in range(timeout * 2):
        time.sleep(0.5)
        try:
            code, h = req("GET", "/api/health", base=base)
            if code == 200 and h and h.get("ok"):
                return h
        except Exception:
            pass
    return None


def port_free(p):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


if not os.path.isdir(DATA):
    print("缺少数据目录 %s" % DATA)
    print("先跑： set FREE_ALBUM_DATA=%s  &&  python desktop\\tools\\e2e\\seed.py" % DATA)
    sys.exit(2)

p0 = PORT
while not port_free(PORT) and PORT < p0 + 40:
    PORT += 1
BASE = "http://127.0.0.1:%d" % PORT

env = dict(os.environ)
env["FREE_ALBUM_PORT"] = str(PORT)
env["FREE_ALBUM_DATA"] = DATA

print("=" * 66)
print("0) 启动 exe  port=%d  data=%s" % (PORT, DATA))
proc = subprocess.Popen([EXE], env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
fails = []
try:
    h = wait_health(BASE)
    if not h:
        print("   !! 健康检查失败")
        sys.exit(1)
    print("   就绪 version=%s frozen=%s" % (h.get("version"), h.get("frozen")))

    c, st = req("POST", "/api/desktop/sync/start", base=BASE)
    sp = st["port"]
    SB = "http://127.0.0.1:%d" % sp
    print("1) 同步服务 port=%s url=%s" % (sp, st.get("url")))

    c, pair = req("POST", "/api/mobile/pair",
                  {"token": st["pair_token"], "device_id": "e2e-quote",
                   "device_name": "e2e"}, base=SB)
    TOK = pair["device_token"]
    print("2) 配对 device_token=%s server.version=%s" % (
        TOK[:6] + "...", pair["server"]["version"]))

    c, mf = req("GET", "/api/mobile/manifest", token=TOK, base=SB)
    a = mf["albums"][0]
    AID = a["id"]
    print("3) manifest album id=%s name=%s" % (AID, a["name"]))
    print("   pack = %s" % json.dumps(a.get("pack"), ensure_ascii=False))
    if "pack" not in a:
        fails.append("manifest 缺 pack 子对象")
    else:
        print("   [OK] manifest 含 pack 子对象")

    c, bd = req("GET", "/api/mobile/albums/%d/bundle" % AID, token=TOK, base=SB)
    withv = [p for p in bd["products"] if p.get("variants")]
    if not withv:
        print("   !! 种子里没有带型号的产品")
        sys.exit(1)
    prod = withv[0]
    print("4) bundle 带型号产品: %s %s" % (prod.get("sku"), prod.get("name")))
    for v in prod["variants"]:
        print("      id=%-3s code=%-5s name=%-14s price=%s" % (
            v.get("id"), v.get("code"), v.get("name") or "(空)", v.get("price_cents")))
    if not prod["variants"][0].get("id"):
        fails.append("variants 缺 id")
    else:
        print("   [OK] variants 含 id / name / spec")

    print("5) 创建报价单")
    c, order = req("POST", "/api/mobile/selections",
                   {"album_id": AID, "title": "潘总试单", "customer": "ACME",
                    "note": "v1.5.0 验证"}, token=TOK, base=SB)
    o = order.get("order") or {}
    oid = o.get("id")
    print("   HTTP %s id=%s 标题=%s 客户=%s 币种=%s" % (
        c, oid, o.get("title"), o.get("customer"), o.get("currency")))

    print("6) 添加多个 SKU（不同型号、不同数量）")
    vs = prod["variants"]
    ids = []
    for v, qty in [(vs[0], 3), (vs[1] if len(vs) > 1 else vs[0], 5)]:
        c, r = req("POST", "/api/mobile/selections/%d/items" % oid,
                   {"product_id": prod["id"], "variant_id": v["id"],
                    "qty": qty, "unit": "套"}, token=TOK, base=SB)
        items = r.get("items") or []
        last = items[-1] if items else {}
        print("   HTTP %s %-5s qty=%-2s 单价=%-6s 小计=%-7s 合计=%-7s merged=%s" % (
            c, v["code"], qty, last.get("unit_price_cents"),
            last.get("subtotal_cents"), r.get("total_cents"), r.get("merged")))
        ids.append(r.get("item_id"))

    print("7) 改数量 3 -> 8（第一项）")
    c, r = req("PATCH", "/api/mobile/selection-items/%d" % ids[0], {"qty": 8},
               token=TOK, base=SB)
    first = (r.get("items") or [{}])[0]
    print("   HTTP %s qty=%s 小计=%s 合计=%s" % (
        c, first.get("qty"), first.get("subtotal_cents"), r.get("total_cents")))

    print("8) 读回报价单")
    c, d = req("GET", "/api/mobile/selections/%d" % oid, token=TOK, base=SB)
    items = d.get("items") or []
    print("   标题=%s 客户=%s 币种=%s  合计=%s分  件数=%s  条目=%d" % (
        d["order"]["title"], d["order"]["customer"], d["order"]["currency"],
        d.get("total_cents"), d.get("qty_total"), len(items)))
    calc = 0
    for it in items:
        sub = it["qty"] * it["unit_price_cents"]
        calc += sub
        ok = sub == it["subtotal_cents"]
        print("      %-26s x%-3s 单价=%-6s 小计=%-7s [%s] 现价=%-6s 价变=%s" % (
            it.get("variant_label") or it.get("product_name"), it["qty"],
            it["unit_price_cents"], it["subtotal_cents"],
            "OK" if ok else "MISMATCH",
            it.get("current_unit_price_cents"), it.get("price_changed")))
        if not ok:
            fails.append("小计不一致 item %s" % it["id"])
    if calc != d.get("total_cents"):
        fails.append("合计不一致 calc=%s api=%s" % (calc, d.get("total_cents")))
    print("   校验 sum(小计)=%s  API 合计=%s -> %s" % (
        calc, d.get("total_cents"),
        "一致" if calc == d.get("total_cents") else "不一致"))

    print("9) 同步当前价")
    c, r = req("POST", "/api/mobile/selections/%d/sync-prices" % oid, {},
               token=TOK, base=SB)
    print("   HTTP %s changed=%s" % (c, r.get("changed")))

    print("10) 生成分享 HTML")
    c, html = req("GET", "/api/mobile/selections/%d/share" % oid,
                  token=TOK, raw=True, base=SB)
    text = html.decode("utf-8", errors="replace")
    print("   HTTP %s bytes=%d" % (c, len(html)))
    kws = ["潘总试单", "ACME"]
    for it in items:
        for k in (it.get("variant_code"), it.get("product_sku")):
            if k:
                kws.append(k)
    for kw in dict.fromkeys(kws):
        hit = kw in text
        print("      含 %-12s : %s" % (kw, hit))
        if not hit:
            fails.append("HTML 缺 %s" % kw)
    out = r"G:\画册\windows\build\quote_e2e.html"
    with open(out, "wb") as f:
        f.write(html)
    print("   已保存:", out)

    req("POST", "/api/desktop/sync/stop", base=BASE)

    print("=" * 66)
    if fails:
        print("FAILED:")
        for f_ in fails:
            print("  -", f_)
        sys.exit(1)
    print("全部通过")
finally:
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except Exception:
        proc.kill()
