"""
1.3.0「询价」语义的端到端验证：真打包 → 真开浏览器看实现出来的查看器。

为什么必须看渲染结果
--------------------
后端测试只能证明 `inquiry=true` 这个字段进了 JSON。客户看到的是一张
HTML —— 「询价」两个字有没有真的出现在价格位置、会不会渲染成「—」
或「¥0.00」、卡片与详情页是否一致，只有真开浏览器才知道。

覆盖四种组合（这是最容易互相串味的四种）：
  A  型号全没价、产品级没价     → 整品询价
  B  型号全没价、产品级有价     → 按录入价统一（不显示询价）
  C  部分型号有价、产品级没价   → 缺的那个型号询价
  D  价格被隐藏（show_price=0）→ 价格另议（不是询价）

运行：python tools/verify_inquiry.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_inquiry"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def api(base, path, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    hdr = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(base + path, data=data, method=method, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"raw": body[:300].decode("utf-8", "ignore")}


def main():
    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "data").mkdir(parents=True, exist_ok=True)

    port = free_port()
    env = dict(os.environ, FREE_ALBUM_DATA=str(OUT / "data"), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(160):
        try:
            with urllib.request.urlopen(base + "/api/fx/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.25)
    else:
        print("服务未起", proc.stdout.read().decode("utf-8", "ignore")[:2000])
        proc.kill(); return 1

    try:
        print("\n== 建册 + 四种价格组合 ==")
        st, j = api(base, "/api/albums", "POST",
                    {"name": "询价验证册", "base_currency": "CNY"})
        aid = j["album"]["id"]
        ck("建册成功", st == 200, str(aid))

        def add_product(sku, name, price=None, variants=(), visible=True):
            st, j = api(base, f"/api/albums/{aid}/products", "POST",
                        {"sku": sku, "name": name, "price_base_cents": price})
            pid = j["product"]["id"]
            for code, vprice in variants:
                st2, j2 = api(base, f"/api/products/{pid}/variants", "POST", {"code": code})
                vid = j2["variant"]["id"]
                if vprice is not None:
                    api(base, f"/api/variants/{vid}", "PATCH",
                        {"price_base_cents": vprice})
            if not visible:
                api(base, f"/api/products/{pid}", "PATCH", {"price_visible": False})
            return pid

        # A 整品询价
        add_product("A-INQ", "整品询价", None, [("H1", None), ("H4", None)])
        # B 型号全空、产品级有价 → 统一价
        add_product("B-UNI", "统一价", 20000, [("H1", None), ("H4", None)])
        # C 部分型号有价、产品级没价 → 缺的那个询价
        add_product("C-PART", "部分型号询价", None, [("H1", 18800), ("H4", None)])
        # D 有价但隐藏
        add_product("D-HID", "隐藏价", 30000, (), visible=False)

        st, j = api(base, f"/api/pack/precheck", "POST",
                    {"album_id": aid, "currencies": ["CNY"]})
        pre = j if "can_pack" in j else j.get("precheck", {})
        ck("缺价不再阻塞打包", pre.get("can_pack") is True, json.dumps(pre, ensure_ascii=False)[:200])
        ck("预检里给了询价提示",
           any("询价" in w.get("message", "") for w in pre.get("warnings", [])),
           json.dumps(pre.get("warnings", []), ensure_ascii=False)[:200])

        print("\n== 真打包 ==")
        st, j = api(base, f"/api/albums/{aid}/pack", "POST", {})
        ck("打包成功", st == 200, str(st) + " " + json.dumps(j, ensure_ascii=False)[:160])
        if st != 200:
            raise SystemExit("打包失败，后续无法验证")
        # 打包接口返回的是裁剪过的子集（不含本地路径），产物用 zip_name/download_url 取。
        # 这是有意的：接口不该把本机绝对路径吐给前端。
        pk = j.get("pack") if isinstance(j.get("pack"), dict) else j
        zip_name = pk.get("zip_name") or ""
        dl = pk.get("download_url") or ""
        ck("响应带 zip_name", bool(zip_name), zip_name)
        ck("响应带下载地址", bool(dl), dl)

        # 解到本地再看 —— 客户拿到的就是这个 zip 解开后的东西
        work = OUT / "unpacked"
        work.mkdir(parents=True, exist_ok=True)
        zip_local = OUT / (zip_name or "pack.zip")
        with urllib.request.urlopen(base + dl, timeout=60) as r:
            zip_local.write_bytes(r.read())
        ck("zip 已下载且非空", zip_local.is_file() and zip_local.stat().st_size > 0,
           f"{zip_local.stat().st_size if zip_local.is_file() else 0} bytes")
        shutil.unpack_archive(str(zip_local), str(work), "zip")
        cands = list(work.rglob("index.html"))
        ck("解出的产物里有 index.html", bool(cands), str(cands[:2]))
        if not cands:
            raise SystemExit("产物里没有查看器")
        viewer = cands[0]
        ck("查看器 index.html 可读", viewer.is_file(), str(viewer))

        raw = viewer.read_text(encoding="utf-8")
        # JSON 是内联进 <script> 的，压缩过（无空格），所以按无空格形态比对
        ck("产物里有 inquiry=true 的条目", '"inquiry":true' in raw.replace(" ", ""), "")
        ck("产物里有「询价」渲染逻辑", "询价" in raw)

        print("\n== 打开查看器，看客户实际看到什么 ==")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            ctx = br.new_context(viewport={"width": 1280, "height": 900},
                                 device_scale_factor=2, locale="zh-CN")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(viewer.as_uri(), wait_until="load")
            pg.wait_for_timeout(700)
            pg.screenshot(path=str(OUT / "01-grid.png"), full_page=True)

            # 卡片区的价格文案
            cards = pg.evaluate("""() => {
              return Array.from(document.querySelectorAll('#grid .card')).map(c => ({
                name: (c.querySelector('.nm')||{}).textContent || '',
                price: (c.querySelector('.pr')||{}).textContent || ''
              }));
            }""")
            by_name = {c["name"]: c["price"].strip() for c in cards}
            ck("A 整品询价 → 显示「询价」", "询价" in by_name.get("整品询价", ""),
               by_name.get("整品询价", "(缺)"))
            ck("A 未渲染成 ¥0 或 —",
               "0.00" not in by_name.get("整品询价", "") and "—" not in by_name.get("整品询价", ""),
               by_name.get("整品询价", ""))
            ck("B 统一价 → 显示 200.00", "200" in by_name.get("统一价", ""),
               by_name.get("统一价", ""))
            ck("B 不显示「询价」", "询价" not in by_name.get("统一价", ""),
               by_name.get("统一价", ""))
            ck("C 起价取有价型号 188", "188" in by_name.get("部分型号询价", ""),
               by_name.get("部分型号询价", ""))
            ck("D 隐藏价 → 「价格另议」", "另议" in by_name.get("隐藏价", ""),
               by_name.get("隐藏价", ""))

            print("\n== 详情页：型号胶囊要标出「询价」==")
            pg.evaluate("""() => {
              const cards = Array.from(document.querySelectorAll('#grid .card'));
              const i = cards.findIndex(c => (c.querySelector('.nm')||{}).textContent === '部分型号询价');
              if (i >= 0) cards[i].click();
            }""")
            pg.wait_for_timeout(500)
            pg.screenshot(path=str(OUT / "02-detail-partial.png"))
            vbtns = pg.evaluate("""() => Array.from(document.querySelectorAll('#lbVars button'))
                 .map(b => b.textContent.trim())""")
            joined = " | ".join(vbtns)
            ck("H1 胶囊有价格", any("188" in t for t in vbtns), joined)
            ck("H4 胶囊标「询价」", any("H4" in t and "询价" in t for t in vbtns), joined)
            detail_price = pg.evaluate("() => (document.getElementById('lbP1')||{}).textContent || ''")
            ck("详情价格区能读到内容", bool(detail_price.strip()), detail_price)

            print("\n== 切到 H4，价格区应变成「询价」==")
            pg.evaluate("""() => {
              const btns = Array.from(document.querySelectorAll('#lbVars button'));
              const h4 = btns.find(b => b.textContent.indexOf('H4') >= 0);
              if (h4) h4.click();
            }""")
            pg.wait_for_timeout(400)
            h4_price = pg.evaluate("() => (document.getElementById('lbP1')||{}).textContent || ''")
            ck("H4 价格区是「询价」", "询价" in h4_price, h4_price)
            ck("H4 未回落显示 H1 的价", "188" not in h4_price, h4_price)
            pg.screenshot(path=str(OUT / "03-detail-h4.png"))

            print("\n== 整品询价的详情页 ==")
            pg.evaluate("() => document.getElementById('lb').classList.remove('on')")
            pg.evaluate("""() => {
              const cards = Array.from(document.querySelectorAll('#grid .card'));
              const i = cards.findIndex(c => (c.querySelector('.nm')||{}).textContent === '整品询价');
              if (i >= 0) cards[i].click();
            }""")
            pg.wait_for_timeout(450)
            a_price = pg.evaluate("() => (document.getElementById('lbP1')||{}).textContent || ''")
            a_note = pg.evaluate("() => (document.getElementById('lbNote')||{}).textContent || ''")
            ck("整品询价详情显示「询价」", "询价" in a_price, a_price)
            ck("给了索取报价的说明", "索取" in a_note or "业务" in a_note, a_note)
            pg.screenshot(path=str(OUT / "04-detail-inquiry.png"))

            ck("查看器无 JS 报错", not errs, str(errs[:3]))
            br.close()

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
    print(f"截图与产物：{OUT}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())