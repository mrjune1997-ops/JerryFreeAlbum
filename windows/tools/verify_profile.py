"""
个人身份（名片）端到端验证：真起 HTTP 服务，真建册建单，真出表读 HTML。

验的是「需求原文里那一条」—— 系统设置里能存多个身份，同步到单产品分享页
与选购单 / 采购单表头。所以这个脚本必须一路验到 quote 渲染出来的 HTML
里真的出现了对应的人名与电话，而不是只验 API 返回 200。

运行：python tools/verify_profile.py
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / "build" / "verify_profile"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def http(url, method="GET", body=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=body, method=method,
                                headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def jpost(url, obj):
    return http(url, "POST", json.dumps(obj).encode(),
                {"Content-Type": "application/json"})


def jpatch(url, obj):
    return http(url, "PATCH", json.dumps(obj).encode(),
                {"Content-Type": "application/json"})


def jget(url):
    st, b, _ = http(url)
    return st, json.loads(b)


def main():
    TMP.mkdir(parents=True, exist_ok=True)
    db = TMP / "album.db"
    if db.exists():
        db.unlink()
    port = free_port()
    env = dict(os.environ, FREE_ALBUM_DATA=str(TMP / "data"), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"

    for _ in range(160):
        try:
            st, _, _ = http(base + "/api/fx/health", timeout=2)
            if st == 200:
                break
        except Exception:
            time.sleep(0.25)
    else:
        print("服务没起来")
        if proc.stdout:
            print(proc.stdout.read().decode("utf-8", "ignore")[:2000])
        proc.kill()
        return 1

    try:
        print("\n== 空库：身份列表为空但不报错 ==")
        st, j = jget(base + "/api/profiles")
        ck("列表 200", st == 200, str(j)[:120])
        ck("count=0", j["count"] == 0, str(j.get("count")))
        ck("default_id 为 null", j["default_id"] is None, str(j["default_id"]))

        print("\n== 建第一条：应自动成为默认 ==")
        st, b, _ = jpost(base + "/api/profiles", {
            "name": "潘俊杰", "title": "销售经理", "company": "示例车灯",
            "phone": "13800138000", "whatsapp": "+86 13800138000",
            "email": "pan@sample.example"})
        j = json.loads(b)
        ck("创建 200", st == 200, str(j)[:160])
        p1 = j["profile"]
        ck("第一张自动设默认", p1["is_default"] is True, str(p1["is_default"]))
        ck("filled=True", p1["filled"] is True, str(p1["filled"]))

        print("\n== 建第二条：不该抢默认 ==")
        st, b, _ = jpost(base + "/api/profiles", {
            "name": "李四", "title": "厂长", "company": "SAMPLE 二厂",
            "phone": "13900139000", "whatsapp": ""})
        j = json.loads(b)
        p2 = j["profile"]
        ck("第二张不是默认", p2["is_default"] is False, str(p2["is_default"]))
        st, j = jget(base + "/api/profiles")
        ck("列表 2 条", j["count"] == 2, str(j["count"]))
        ck("默认仍指向第一张", j["default_id"] == p1["id"],
           f'{j["default_id"]} vs {p1["id"]}')
        ck("默认排在最前", j["profiles"][0]["id"] == p1["id"],
           f'first={j["profiles"][0]["id"]}')

        print("\n== 改默认：唯一性靠部分唯一索引，不能同时两张默认 ==")
        st, b, _ = http(base + f"/api/profiles/{p2['id']}/default", "POST")
        j = json.loads(b)
        ck("设默认 200", st == 200, str(j)[:120])
        st, j = jget(base + "/api/profiles")
        defaults = [p for p in j["profiles"] if p["is_default"]]
        ck("只有一张是默认", len(defaults) == 1, str(len(defaults)))
        ck("默认换成了第二张", j["default_id"] == p2["id"], str(j["default_id"]))
        # 换回来，后面验表头用第一张
        http(base + f"/api/profiles/{p1['id']}/default", "POST")

        print("\n== 修改：空串要能清掉（不是「没传」）==")
        st, b, _ = jpatch(base + f"/api/profiles/{p2['id']}", {"phone": ""})
        j = json.loads(b)
        ck("清空电话 200", st == 200, str(j)[:120])
        ck("电话已成空串", j["profile"]["phone"] == "", repr(j["profile"]["phone"]))
        ck("其余字段未动", j["profile"]["name"] == "李四", j["profile"]["name"])

        st, b, _ = jpatch(base + f"/api/profiles/{p2['id']}", {})
        j = json.loads(b)
        ck("空 body 被拒 400", st == 400, str(st))
        ck("错误码 NOTHING_TO_UPDATE",
           j.get("error", {}).get("code") == "NOTHING_TO_UPDATE",
           str(j.get("error", {}).get("code")))

        st, b, _ = jpatch(base + "/api/profiles/99999", {"name": "X"})
        ck("改不存在的身份 404", st == 404, str(st))

        print("\n== 建册 + 建单，准备验表头 ==")
        st, b, _ = jpost(base + "/api/albums", {
            "name": "名片测试册", "base_currency": "CNY"})
        j = json.loads(b)
        ck("建册 200", st == 200, str(j)[:120])
        aid = j["album"]["id"]

        st, b, _ = jpost(base + f"/api/albums/{aid}/products", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K",
            "price_base_cents": 12800})
        j = json.loads(b)
        ck("建产品 200", st == 200, str(j)[:120])
        pid = j["product"]["id"]

        st, b, _ = jpost(base + f"/api/albums/{aid}/selections", {
            "title": "ACME 首批试单", "customer": "ACME"})
        j = json.loads(b)
        ck("建选购单 200", st == 200, str(j)[:120])
        sid = j["order"]["id"]
        ck("新单默认跟随默认身份",
           j["profile"] and j["profile"]["id"] == p1["id"],
           str(j.get("profile", {}).get("id")))

        st, b, _ = jpost(base + f"/api/selections/{sid}/items", {
            "product_id": pid, "qty": 2})
        ck("加行 200", st == 200, str(json.loads(b))[:100])

        print("\n== 指定身份：这张单改用第二张名片 ==")
        st, b, _ = jpatch(base + f"/api/selections/{sid}", {"profile_id": p2["id"]})
        j = json.loads(b)
        ck("指定身份 200", st == 200, str(j)[:120])
        ck("单子 profile.id 已变", j["profile"]["id"] == p2["id"],
           str(j.get("profile", {}).get("id")))
        ck("order.profile_id 已落库", j["order"]["profile_id"] == p2["id"],
           str(j["order"].get("profile_id")))

        st, b, _ = jpatch(base + f"/api/selections/{sid}",
                          {"profile_id": p2["id"], "clear_profile": True})
        j = json.loads(b)
        ck("同时指定与清空被拒 400", st == 400, str(st))
        ck("错误码 CONFLICTING_UPDATE",
           j.get("error", {}).get("code") == "CONFLICTING_UPDATE",
           str(j.get("error", {}).get("code")))

        print("\n== 出表：HTML 里必须有这张名片的信息 ==")
        st, b, _ = http(base + f"/api/selections/{sid}/share", "POST")
        j = json.loads(b)
        ck("生成分享 200", st == 200, str(j)[:160])
        html = Path(j["path"]).read_text(encoding="utf-8")
        ck("表头有姓名", "李四" in html, "")
        ck("表头有职位", "厂长" in html, "")
        ck("表头有公司", "SAMPLE 二厂" in html, "")
        # 第二张的 phone 刚被清空，就绝不能出现第一张的号码
        ck("没有串到别的身份的电话", "13800138000" not in html, "")
        ck("已清空的电话不渲染空标签",
           not re.search(r"<i>电话</i>\s*<b>\s*</b>", html), "")

        print("\n== 切回默认身份：HTML 应换成第一张 ==")
        st, b, _ = jpatch(base + f"/api/selections/{sid}", {"clear_profile": True})
        j = json.loads(b)
        ck("清回默认 200", st == 200, str(j)[:120])
        ck("profile_id 已置 NULL", j["order"]["profile_id"] is None,
           str(j["order"].get("profile_id")))
        ck("回落为默认身份", j["profile"]["id"] == p1["id"],
           str(j.get("profile", {}).get("id")))

        st, b, _ = http(base + f"/api/selections/{sid}/share", "POST")
        j = json.loads(b)
        html = Path(j["path"]).read_text(encoding="utf-8")
        ck("表头换成默认的人", "潘俊杰" in html, "")
        ck("默认的电话出现", "13800138000" in html, "")
        ck("第二张的公司未出现", "SAMPLE 二厂" not in html, "")

        print("\n== 删非默认身份：不该有人顶上来 ==")
        st, b, _ = jpatch(base + f"/api/selections/{sid}", {"profile_id": p2["id"]})
        ck("再次指定第二张", st == 200, str(st))
        # 此刻默认仍是 p1，删 p2 不该触发顶替
        st, b, _ = http(base + f"/api/profiles/{p2['id']}", "DELETE")
        j = json.loads(b)
        ck("删身份 200", st == 200, str(j)[:160])
        ck("删非默认时 promoted=0", j.get("promoted") == 0, str(j.get("promoted")))
        ck("默认仍是 p1", j.get("default_id") == p1["id"], str(j.get("default_id")))
        st, j = jget(base + f"/api/selections/{sid}")
        ck("单子 profile_id 被置 NULL", j["order"]["profile_id"] is None,
           str(j["order"].get("profile_id")))
        ck("单子回落默认身份", j["profile"]["id"] == p1["id"],
           str(j["profile"]["id"]))

        print("\n== 删默认身份：必须有人顶上来，且告诉前端是谁 ==")
        st, b, _ = jpost(base + "/api/profiles", {
            "name": "王五", "company": "SAMPLE 三厂", "phone": "13700137000",
            "is_default": True})
        j = json.loads(b)
        p3 = j["profile"]
        ck("新建即默认 200", st == 200 and p3["is_default"] is True, str(j)[:120])
        st, b, _ = http(base + f"/api/profiles/{p3['id']}", "DELETE")
        j = json.loads(b)
        ck("删默认身份 200", st == 200, str(j)[:160])
        ck("promoted 指向 p1", j.get("promoted") == p1["id"], str(j.get("promoted")))
        ck("promoted_profile 带名字",
           (j.get("promoted_profile") or {}).get("name") == "潘俊杰",
           str(j.get("promoted_profile")))
        ck("default_id 同步为 p1", j.get("default_id") == p1["id"],
           str(j.get("default_id")))

        print("\n== 出表币种：只换符号，不动数字 ==")
        st, b, _ = jpatch(base + f"/api/selections/{sid}", {"currency": "USD"})
        j = json.loads(b)
        ck("改币种 200", st == 200, str(j)[:120])
        ck("currency 已变 USD", j["currency"] == "USD", j["currency"])
        ck("明细单价未换算",
           j["items"][0]["unit_price_cents"] == 12800,
           str(j["items"][0]["unit_price_cents"]))
        st, b, _ = http(base + f"/api/selections/{sid}/share", "POST")
        html = Path(json.loads(b)["path"]).read_text(encoding="utf-8")
        ck("HTML 用美元符号", "US$" not in html and "$128.00" in html, "")
        st, b, _ = jpatch(base + f"/api/selections/{sid}", {"currency": "CN"})
        ck("非法币种被拒 422/400", st in (400, 422), str(st))

        print("\n== 删最后一张身份：单子表头空着但不出错 ==")
        st, b, _ = http(base + f"/api/profiles/{p1['id']}", "DELETE")
        j = json.loads(b)
        ck("删最后一张 200", st == 200, str(j)[:120])
        ck("promoted=0（没人可顶）", j.get("promoted") == 0, str(j.get("promoted")))
        st, j = jget(base + f"/api/selections/{sid}")
        ck("单子仍可读", st == 200, str(st))
        ck("profile 为 null", j["profile"] is None, str(j["profile"]))
        st, b, _ = http(base + f"/api/selections/{sid}/share", "POST")
        ck("无身份时仍能出表", st == 200, str(st))

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()

    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
    for n, e in FAIL:
        print("  FAIL:", n, e)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())