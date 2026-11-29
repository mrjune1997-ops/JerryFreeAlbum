"""
包装盒画册 + 跨画册调用产品 的端到端验收。

为什么要这一层
--------------
`server/test_refs.py` 已经有 20 条测试，但它们直接调 `db.add_refs()` 之类的
函数。这证明不了界面那条路是通的：

  * 普通画册里**不**该出现「调用其他画册产品」按钮 —— 出现了用户会以为
    自己的册子能混装别人的货；
  * 包装盒画册里该出现，而且点开真能列出「别的画册」的产品（不是本册的）；
  * 引用进来的价格必须按**源画册**的规则算。同一款灯在灯册里报 140.80，
    引进盒册（规则 15%）后不能变成 147.20 —— 两个数字给客户看就是两种报价；
  * 引用不该改变打包产物内容，所以 revision 不能变。变了客户手机会收到
    「有新版本」但内容其实没变，下次真改了他就懒得更新了；
  * 切回普通画册后按钮要消失，但引用记录**必须留着**（用户只是改主意）。

运行：python tools/verify_refs_ui.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_refs_ui"
DATA = OUT / "data"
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


def http(url, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, method=method, data=data,
        headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", "replace")}


def main():
    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    DATA.mkdir(parents=True, exist_ok=True)

    port = free_port()
    env = dict(os.environ, FREE_ALBUM_DATA=str(DATA), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    ok = False
    for _ in range(240):
        try:
            with urllib.request.urlopen(base + "/api/fx/health", timeout=2) as r:
                if r.status == 200:
                    ok = True
                    break
        except Exception:
            time.sleep(0.25)
    if not ok:
        proc.terminate()
        print("服务没起来：\n" + (proc.stdout.read().decode("utf-8", "replace")
                                  if proc.stdout else "")[-2500:])
        return 1

    try:
        print("== 准备：灯画册（规则 10%）+ 盒画册（规则 15%）==")
        # 灯册：两个产品，价格能被 10% 规则算出好认的数
        aid = http(base + "/api/albums", "POST", {
            "name": "YOBIS 灯具", "base_currency": "CNY",
            "rule_percent": 10})[1]["album"]["id"]
        p_h4 = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 前照灯 H4", "sku": "H4-6000K", "category": "前照灯",
            "price_base_cents": 12800})[1]["product"]["id"]
        p_h11 = http(base + f"/api/albums/{aid}/products", "POST", {
            "name": "LED 雾灯 H11", "sku": "H11-FOG", "category": "雾灯",
            "price_base_cents": 6800})[1]["product"]["id"]
        # 盒册：自己的盒型产品，规则 15%
        bid = http(base + "/api/albums", "POST", {
            "name": "YOBIS 包装盒", "base_currency": "CNY",
            "rule_percent": 15})[1]["album"]["id"]
        p_box = http(base + f"/api/albums/{bid}/products", "POST", {
            "name": "彩盒 20×12×8", "sku": "BOX-2012",
            "price_base_cents": 500})[1]["product"]["id"]
        st, j = http(base + f"/api/albums/{bid}/kind", "PATCH", {"kind": "packaging"})
        ck("切包装盒画册 200", st == 200, str(st))
        ck("kind 落库为 packaging",
           j.get("album", {}).get("kind") == "packaging",
           str(j.get("album", {}).get("kind")))

        rev_before = j["album"]["revision"]

        print("\n== 接口层：候选只含别的画册的产品 ==")
        st, cand = http(base + f"/api/albums/{bid}/refs/candidates")
        ck("候选接口 200", st == 200, str(st))
        ids = [p["id"] for p in cand.get("products", [])]
        ck("候选里有灯册两个产品", p_h4 in ids and p_h11 in ids, str(ids))
        ck("候选里没有本册的盒型产品", p_box not in ids, str(ids))
        h4 = [p for p in cand["products"] if p["id"] == p_h4][0]
        ck("候选价按源册 10% 算（12800 → 14080）",
           h4["final_cents"] == 14080, str(h4["final_cents"]))
        ck("候选带源画册名", h4.get("album_name") == "YOBIS 灯具",
           str(h4.get("album_name")))

        print("\n== 接口层：引用不递增 revision ==")
        st, _ = http(base + f"/api/albums/{bid}/refs", "POST",
                     {"product_ids": [p_h4]})
        ck("引用接口 200", st == 200, str(st))
        st, a1 = http(base + f"/api/albums/{bid}")
        ck("引用后 revision 没变", a1["album"]["revision"] == rev_before,
           f'{rev_before} → {a1["album"]["revision"]}')

        st, cur = http(base + f"/api/albums/{bid}/refs")
        ck("已引用 1 项", cur.get("count") == 1, str(cur.get("count")))
        r0 = cur["refs"][0]
        ck("引用价还是源册的 14080", r0["final_cents"] == 14080,
           str(r0["final_cents"]))
        ck("引用带源册规则 10%", r0["rule_percent"] == 10.0,
           str(r0["rule_percent"]))

        print("\n== 重复引用是幂等的 ==")
        st, j = http(base + f"/api/albums/{bid}/refs", "POST",
                     {"product_ids": [p_h4]})
        ck("重复引用仍 200", st == 200, str(st))
        st, cur = http(base + f"/api/albums/{bid}/refs")
        ck("重复引用后仍是 1 项（不堆行）", cur.get("count") == 1,
           str(cur.get("count")))

        print("\n== 引用自己的画册要被拒 ==")
        st, j = http(base + f"/api/albums/{aid}/refs", "POST",
                     {"product_ids": [p_h4]}) if False else (None, None)
        # 灯册不是 packaging，但接口本身不限制类型；这里验的是「引用本册产品」被拒
        st, j = http(base + f"/api/albums/{bid}/refs", "POST",
                     {"product_ids": [p_box]})
        ck("引用本册自己的产品被拒（400）", st == 400, f"{st} {json.dumps(j, ensure_ascii=False)[:120]}")

        # 清空，交给界面从零开始做
        http(base + f"/api/albums/{bid}/refs", "DELETE")

        print("\n== 界面：普通画册不出现按钮，包装盒画册出现 ==")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            print("缺 playwright")
            return 2

        with sync_playwright() as pw:
            br = pw.chromium.launch()
            ctx = br.new_context(viewport={"width": 1440, "height": 900},
                                 device_scale_factor=1, locale="zh-CN")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append("console:" + m.text)
                  if m.type == "error" else None)

            pg.goto(base + "/app", wait_until="networkidle")
            pg.wait_for_timeout(1200)
            pg.screenshot(path=str(OUT / "01-list.png"))

            # 进灯册：按钮必须隐藏
            pg.evaluate(f"openAlbum({aid})")
            pg.wait_for_timeout(900)
            disp_a = pg.evaluate(
                "() => getComputedStyle(document.getElementById('btnRefs')).display")
            ck("普通画册里「调用其他画册产品」不显示", disp_a == "none", disp_a)

            # 进盒册：按钮必须露出
            pg.evaluate(f"openAlbum({bid})")
            pg.wait_for_timeout(900)
            disp_b = pg.evaluate(
                "() => getComputedStyle(document.getElementById('btnRefs')).display")
            ck("包装盒画册里按钮显示出来", disp_b != "none", disp_b)

            print("\n== 界面：点开引用面板 ==")
            pg.locator("#btnRefs").click()
            pg.wait_for_timeout(700)
            ck("弹层已打开",
               pg.locator("#mRefs").evaluate("el => el.classList.contains('on')"))
            sub = pg.locator("#refsSub").inner_text()
            ck("子标题说明「引用不复制」", "引用不复制" in sub, sub[:60])
            pg.screenshot(path=str(OUT / "02-refs-empty.png"))

            cands = pg.locator("#refsCand .refsrow")
            ck("候选列出现两行", cands.count() == 2, str(cands.count()))
            names = " | ".join(cands.all_inner_texts())
            ck("候选里有 H4", "H4" in names, names[:80])
            ck("候选里没有本册的盒型", "BOX-2012" not in names, names[:80])
            ck("候选价按源册规则显示 ¥140.80", "140.80" in names, names[:120])
            ck("候选标了来源画册", "YOBIS 灯具" in names, names[:120])

            print("\n== 界面：引用第一项 ==")
            cands.first.locator("button.pri").click()
            pg.wait_for_timeout(800)
            ck("已引用计数变 1",
               pg.locator("#refsCount").inner_text().strip() == "1",
               pg.locator("#refsCount").inner_text())
            cur_rows = pg.locator("#refsCur .refsrow")
            ck("右栏出现一行", cur_rows.count() == 1, str(cur_rows.count()))
            cur_txt = cur_rows.first.inner_text()
            ck("右栏写明来自哪本册", "来自《YOBIS 灯具》" in cur_txt, cur_txt[:100])
            ck("左栏该行变成「已引用」且不可再点",
               pg.locator("#refsCand .refsrow").first.locator(
                   "button[disabled]").count() == 1)
            pg.screenshot(path=str(OUT / "03-refs-one.png"))

            print("\n== 界面：搜索过滤 ==")
            pg.fill("#refsSearch", "H11")
            pg.wait_for_timeout(500)
            n = pg.locator("#refsCand .refsrow").count()
            ck("搜 H11 后只剩 1 个候选", n == 1, str(n))
            t = pg.locator("#refsCand").inner_text()
            ck("留下来的确实是 H11", "H11" in t, t[:80])
            pg.fill("#refsSearch", "")
            pg.wait_for_timeout(500)
            ck("清空搜索后恢复两行",
               pg.locator("#refsCand .refsrow").count() == 2,
               str(pg.locator("#refsCand .refsrow").count()))

            print("\n== 界面：引用第二项再逐项移除 ==")
            pg.locator("#refsCand .refsrow").nth(1).locator("button.pri").click()
            pg.wait_for_timeout(800)
            ck("已引用计数变 2",
               pg.locator("#refsCount").inner_text().strip() == "2",
               pg.locator("#refsCount").inner_text())

            pg.locator("#refsCur .refsrow").first.locator("button.danger").click()
            pg.wait_for_timeout(800)
            ck("移除一项后只剩 1",
               pg.locator("#refsCount").inner_text().strip() == "1",
               pg.locator("#refsCount").inner_text())

            pg.screenshot(path=str(OUT / "04-refs-two.png"))

            print("\n== 界面：全部移除回到空态 ==")
            pg.locator("#mRefs button", has_text="全部移除").click()
            pg.wait_for_timeout(800)
            ck("计数归零",
               pg.locator("#refsCount").inner_text().strip() == "0",
               pg.locator("#refsCount").inner_text())
            empty = pg.locator("#refsCur").inner_text()
            ck("空态给出下一步提示", "还没有引用任何产品" in empty, empty[:60])

            # 重新引用两项，留给后面的「切类型后仍保留」
            for i in range(2):
                pg.locator("#refsCand .refsrow").nth(i).locator("button.pri").click()
                pg.wait_for_timeout(600)
            ck("重新引用到 2 项",
               pg.locator("#refsCount").inner_text().strip() == "2",
               pg.locator("#refsCount").inner_text())

            pg.evaluate("closeDlg('mRefs')")
            pg.wait_for_timeout(300)

            print("\n== 引用不影响打包内容 ==")
            st, a2 = http(base + f"/api/albums/{bid}")
            ck("界面操作后 revision 仍是原值",
               a2["album"]["revision"] == rev_before,
               f'{rev_before} → {a2["album"]["revision"]}')

            print("\n== 切回普通画册：按钮消失、引用保留 ==")
            st, j = http(base + f"/api/albums/{bid}/kind", "PATCH", {"kind": "normal"})
            ck("切回 normal 200", st == 200, str(st))
            pg.reload(wait_until="networkidle")
            pg.wait_for_timeout(1000)
            pg.evaluate(f"openAlbum({bid})")
            pg.wait_for_timeout(900)
            disp = pg.evaluate(
                "() => getComputedStyle(document.getElementById('btnRefs')).display")
            ck("切回普通画册后按钮消失", disp == "none", disp)
            st, cur2 = http(base + f"/api/albums/{bid}/refs")
            ck("引用记录仍然保留（2 项）", cur2.get("count") == 2,
               str(cur2.get("count")))

            print("\n== 移除源产品后引用自动消失 ==")
            # 路由是 DELETE /api/products/{id}，不在画册下面
            st, _ = http(base + f"/api/products/{p_h11}", "DELETE")
            ck("删源产品 200", st == 200, str(st))
            st, cur3 = http(base + f"/api/albums/{bid}/refs")
            ck("引用数减到 1（级联删除）", cur3.get("count") == 1,
               str(cur3.get("count")))
            left = [r["product_id"] for r in (cur3.get("refs") or [])]
            ck("剩的正好是 H4 那条", left == [p_h4], str(left))

            pg.screenshot(path=str(OUT / "05-after-kind-switch.png"))
            ck("没有 JS 报错", not errs, " | ".join(errs[:3]))
            br.close()

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()

    print(f"\n通过 {len(PASS)} / 共 {len(PASS) + len(FAIL)}")
    if FAIL:
        print("\n失败项：")
        for n, e in FAIL:
            print("  -", n, e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
