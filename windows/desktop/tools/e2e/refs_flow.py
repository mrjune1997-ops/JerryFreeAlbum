"""端到端验证：包装盒画册「调用其他画册产品」面板。

为什么要这个脚本
----------------
`test_refs.py` 验的是 db 层语义，接口层由 curl 验过，但**面板能不能开、点了
按钮有没有反应**这两件事只有真浏览器能答。本次改动涉及三处容易错的地方：

  1. `#btnRefs` 的显隐挂在 `a.kind` 上 —— 但 `openAlbum()` 拿的是列表里的对象，
     如果 `album_summary` 没把 kind 带出来，按钮永远不显示，而接口测试全绿。
  2. 两栏联动。加完一条之后左边必须变成「已引用」disabled，否则用户会再点一次。
  3. 引用不递增 revision —— 点完不该出现「有变更」之类的提示。

所以这里走**真实点击路径**：列表 → 卡片 → 顶栏按钮 → 面板 → 引用 → 移除。

前置数据用官方 db 函数造两本画册（不是手写 SQL），因为要验的就是
「从 A 册引用到 B 册」这条真路径。

跑法（自带服务起停，端口 8813）：
    python desktop/tools/e2e/refs_flow.py
截图落在 build/e2e-shots/refs-*.png。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

DATA = ROOT / "build" / "_e2e_refs"
PORT = 8813
BASE = f"http://127.0.0.1:{PORT}"
OUT = ROOT / "build" / "e2e-shots"
OUT.mkdir(parents=True, exist_ok=True)

FILES = []          # (key, ok, detail)
errs = []


def chk(key, ok, detail=""):
    FILES.append((key, bool(ok), detail))
    print(("  PASS  " if ok else "  FAIL  ") + key + ("  " + str(detail) if detail else ""))
    return ok


def health(timeout=60):
    for _ in range(timeout * 2):
        time.sleep(0.5)
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
    return False


def seed():
    """两本画册：灯（10%）+ 包装盒（15%），各自有产品。

    包装盒册的规则刻意设成 15%，与灯册的 10% 不同 —— 引用进来的价格必须
    按**源册** 10% 算。这是整个模块的核心语义，界面上要能肉眼验。
    """
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)
    os.environ["FREE_ALBUM_DATA"] = str(DATA)

    from server import db

    conn = db.connect()
    try:
        with db.transaction(conn):
            lamp = db.create_album(conn, "灯具主册", "CNY", 10)
            db.create_product(conn, lamp, "FL-200", name="LED投光灯 FL-200",
                              category="LED投光灯", price_base_cents=100000)
            db.create_product(conn, lamp, "FL-300", name="LED路灯 FL-300",
                              category="LED路灯", price_base_cents=50000)

            box = db.create_album(conn, "包装盒画册", "CNY", 15)
            db.create_product(conn, box, "BOX-A", name="彩盒 BOX-A",
                              category="包装盒", price_base_cents=3000)
            db.set_album_kind(conn, box, "packaging")
            print("seeded lamp=", lamp, "box=", box)
    finally:
        conn.close()


def main():
    seed()

    env = dict(os.environ)
    env["FREE_ALBUM_DATA"] = str(DATA)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--port", str(PORT), "--log-level", "warning"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not health():
            print("服务没起来，退出")
            return 1
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(viewport={"width": 1440, "height": 900}, locale="zh-CN")
            pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
            pg.on("console", lambda m: errs.append("console: " + m.text)
                  if m.type == "error" else None)

            pg.goto(BASE + "/app", wait_until="domcontentloaded")
            pg.wait_for_selector("#albumGrid .card.cat", timeout=20000)
            pg.wait_for_timeout(600)
            cards = pg.eval_on_selector_all("#albumGrid .card.cat", "e=>e.length")
            chk("列表两张卡片（灯 + 盒）", cards == 2, f"got {cards}")
            pg.screenshot(path=str(OUT / "refs-01-list.png"))

            # ---- 普通画册不该有引用入口 ----
            # 按名字点，不靠索引：列表按 updated_at 排，谁在前不归本脚本管。
            pg.click("#albumGrid .card.cat:has-text('灯具主册')")
            pg.wait_for_selector("#p-work.on", timeout=10000)
            pg.wait_for_timeout(800)
            name0 = pg.evaluate("curAlbum && curAlbum.name")
            # kind 不在 curAlbum 上 —— openAlbum() 刻意只存 id/name/cur，
            # 类型永远从 ALBUMS 现取，避免本地副本与后端打架。所以这里也照办。
            kind0 = pg.evaluate(
                "var a=(window.ALBUMS||[]).filter(function(x){"
                "return x.id===curAlbum.id})[0]; a ? a.kind : 'MISSING'")
            disp0 = pg.eval_on_selector("#btnRefs", "e=>getComputedStyle(e).display")
            chk("进入的是灯具主册", name0 == "灯具主册", name0)
            chk("灯具册 kind=normal", kind0 == "normal", kind0)
            chk("普通画册隐藏引用入口", disp0 == "none", disp0)

            # ---- 回列表，进包装盒画册 ----
            pg.click(".nav button[data-p='list']")
            pg.wait_for_selector("#albumGrid .card.cat", timeout=10000)
            pg.wait_for_timeout(500)
            pg.click("#albumGrid .card.cat:has-text('包装盒画册')")
            pg.wait_for_selector("#p-work.on", timeout=10000)
            pg.wait_for_timeout(900)
            name1 = pg.evaluate("curAlbum && curAlbum.name")
            kind1 = pg.evaluate(
                "var a=(window.ALBUMS||[]).filter(function(x){"
                "return x.id===curAlbum.id})[0]; a ? a.kind : 'MISSING'")
            disp1 = pg.eval_on_selector("#btnRefs", "e=>getComputedStyle(e).display")
            chk("进入的是包装盒画册", name1 == "包装盒画册", name1)
            chk("盒册 kind=packaging", kind1 == "packaging", kind1)
            chk("包装盒画册显示引用入口", disp1 != "none", disp1)
            pg.screenshot(path=str(OUT / "refs-02-work.png"))

            # ---- 打开面板 ----
            pg.click("#btnRefs")
            pg.wait_for_timeout(1200)
            chk("面板已打开", pg.is_visible("#mRefs"), "")
            cur_n = pg.eval_on_selector_all("#refsCur .refsrow", "e=>e.length")
            cand_n = pg.eval_on_selector_all("#refsCand .refsrow", "e=>e.length")
            chk("已引用为空", cur_n == 0, f"rows={cur_n}")
            chk("候选有 2 个（灯册的两款）", cand_n == 2, f"rows={cand_n}")
            # 盒册自己的产品不能出现在候选里
            cand_txt = pg.inner_text("#refsCand")
            chk("候选不含本册产品 BOX-A", "BOX-A" not in cand_txt, "")
            pg.screenshot(path=str(OUT / "refs-03-panel-empty.png"))

            # ---- 引用第一个 ----
            pg.click("#refsCand .refsrow button.btn.pri >> nth=0")
            pg.wait_for_timeout(1400)
            cur_n2 = pg.eval_on_selector_all("#refsCur .refsrow", "e=>e.length")
            chk("引用后已引用 1 条", cur_n2 == 1, f"rows={cur_n2}")
            dis_n = pg.eval_on_selector_all(
                "#refsCand .refsrow button[disabled]", "e=>e.length")
            chk("左边对应按钮变「已引用」并禁用", dis_n == 1, f"disabled={dis_n}")

            # 价格必须按源册 10%（100000 → 110000），不能按盒册 15%（115000）
            cur_txt = pg.inner_text("#refsCur")
            chk("价格按源册 10% 算 = ¥1,100.00", "1,100" in cur_txt or "1100" in cur_txt,
                cur_txt.replace("\n", " | ")[:120])
            chk("未按盒册 15% 误算（无 1,150）", "1,150" not in cur_txt, "")
            chk("显示来源画册", "灯具主册" in cur_txt, "")
            pg.screenshot(path=str(OUT / "refs-04-panel-added.png"))

            # ---- 关掉面板，产品数不该变 ----
            # 关闭按钮已统一成右上角的 ×（.dlg-x），不再是一个「关闭」文字按钮
            pg.click("#mRefs .dlg-x")
            pg.wait_for_timeout(600)
            cnt = pg.evaluate(
                "var e=document.querySelector('#p-work .cnt')||document.querySelector('.fbar')"
                "; e ? e.innerText : ''")
            print("footer:", str(cnt).replace("\n", " ")[:80])

            # ---- 再开面板，移除 ----
            pg.click("#btnRefs")
            pg.wait_for_timeout(1000)
            back_n = pg.eval_on_selector_all("#refsCur .refsrow", "e=>e.length")
            chk("重开面板仍是 1 条（已落库）", back_n == 1, f"rows={back_n}")
            pg.click("#refsCur .refsrow button.danger >> nth=0")
            pg.wait_for_timeout(1400)
            cur_n3 = pg.eval_on_selector_all("#refsCur .refsrow", "e=>e.length")
            chk("移除后已引用归零", cur_n3 == 0, f"rows={cur_n3}")
            pri_back = pg.eval_on_selector_all(
                "#refsCand .refsrow button.btn.pri", "e=>e.length")
            chk("左边按钮恢复可点（2 个）", pri_back == 2, f"pri={pri_back}")

            # ---- 搜索过滤 ----
            pg.fill("#refsSearch", "路灯")
            pg.wait_for_timeout(900)
            filt = pg.eval_on_selector_all("#refsCand .refsrow", "e=>e.length")
            chk("搜索「路灯」只剩 1 条", filt == 1, f"rows={filt}")
            pg.fill("#refsSearch", "")
            pg.wait_for_timeout(900)

            b.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    print("\nconsole/page errors:", errs[:6] if errs else "none")
    bad = [f for f in FILES if not f[1]]
    print(f"\n{len(FILES) - len(bad)}/{len(FILES)} 通过")
    return 1 if bad or errs else 0


if __name__ == "__main__":
    sys.exit(main())
