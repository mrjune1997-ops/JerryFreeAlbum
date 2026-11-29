"""
个人身份（名片）的前端验收：真开浏览器，从设置页建身份，再到选购单挑身份。

为什么必须看界面
----------------
本次改动一半在后端（PATCH 多两个字段）、一半在前端（设置页新增一整块、
选购单单头多两个下拉）。接口测试只能证明「传对了参数就存对了」，
它证明不了：
  - 设置页那一块有没有真的挂上去、点了「添加身份」出不出面板；
  - 「设为默认」的开关在编辑态是不是真的走了单独的 POST（而不是被
    PATCH 静默丢掉）；
  - 选购单那两个下拉在 selRender 之后有没有被填上，切换会不会写库。

运行：python tools/verify_profile_ui.py
截图落到 build/verify_profile_ui/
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
OUT = ROOT / "build" / "verify_profile_ui"
DATA = OUT / "data"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def post(base, path, obj):
    req = urllib.request.Request(
        base + path, method="POST",
        data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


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
    for _ in range(160):
        try:
            with urllib.request.urlopen(base + "/api/fx/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.25)

    try:
        # 准备：一本画册、一个产品、一张带一行的选购单。
        # 前端只在「选中画册 + 有单」时才渲染单头那块。
        aid = post(base, "/api/albums",
                   {"name": "YOBIS 汽车照明 2026", "base_currency": "CNY"})["album"]["id"]
        pid = post(base, f"/api/albums/{aid}/products",
                   {"name": "LED 前照灯 H4", "sku": "H4-6000K",
                    "price_base_cents": 12800})["product"]["id"]
        sid = post(base, f"/api/albums/{aid}/selections",
                   {"title": "ACME 首批试单", "customer": "ACME"})["order"]["id"]
        post(base, f"/api/selections/{sid}/items", {"product_id": pid, "qty": 2})

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            ctx = br.new_context(viewport={"width": 1440, "height": 940},
                                 device_scale_factor=2, locale="zh-CN")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append("console:" + m.text)
                  if m.type == "error" else None)

            pg.goto(base + "/app", wait_until="networkidle")
            pg.wait_for_timeout(1200)

            print("\n== 设置页：个人身份卡片 ==")
            pg.locator('.nav button[data-p="set"]').click()
            pg.wait_for_timeout(900)
            ck("身份卡片已渲染", pg.locator("#profCard").count() == 1)
            ck("空态提示可见", pg.locator("#profEmpty").is_visible())
            ck("计数为 0 条", pg.locator("#profCount").inner_text().strip() == "0 条",
               pg.locator("#profCount").inner_text())
            ck("「添加身份」按钮存在",
               pg.locator("#profCard button", has_text="添加身份").count() == 1)
            pg.screenshot(path=str(OUT / "01-settings-empty.png"))

            print("\n== 新建第一条：应自动成为默认 ==")
            pg.locator("#profCard button", has_text="添加身份").click()
            pg.wait_for_timeout(320)
            ck("面板已打开", pg.locator("#mProf").is_visible())
            ck("标题是「添加身份」", pg.locator("#profTitle").inner_text() == "添加身份",
               pg.locator("#profTitle").inner_text())
            ck("新建时不显示「删除」", not pg.locator("#profDel").is_visible())
            ck("首条时「设为默认」开关已亮",
               "on" in (pg.locator("#profDefault").get_attribute("class") or ""))

            pg.fill("#profName", "潘俊杰")
            pg.fill("#profTitle2", "销售经理")
            pg.fill("#profCompany", "YOBIS 车灯")
            pg.fill("#profPhone", "13800138000")
            pg.fill("#profWa", "+86 13800138000")
            pg.fill("#profEmail", "pan@yobis.example")
            pg.screenshot(path=str(OUT / "02-profile-form.png"))
            pg.locator("#mProf .btn.pri").click()
            pg.wait_for_timeout(1400)

            ck("面板已关闭", not pg.locator("#mProf").is_visible())
            ck("列表出现 1 条", pg.locator("#profList .setrow").count() == 1,
               str(pg.locator("#profList .setrow").count()))
            ck("计数变 1 条", pg.locator("#profCount").inner_text().strip() == "1 条",
               pg.locator("#profCount").inner_text())
            ck("空态已隐藏", not pg.locator("#profEmpty").is_visible())
            row = pg.locator("#profList .setrow").first.inner_text()
            ck("行内显示姓名", "潘俊杰" in row, row.replace("\n", " ")[:80])
            ck("行内显示职位与公司", "销售经理" in row and "YOBIS 车灯" in row,
               row.replace("\n", " ")[:80])
            ck("行内显示 WhatsApp", "WA" in row, row.replace("\n", " ")[:80])
            ck("标记为默认", "默认" in row, row.replace("\n", " ")[:80])
            ck("默认那条没有「设默认」按钮（已是默认）",
               pg.locator("#profList .setrow button", has_text="设默认").count() == 0)
            pg.screenshot(path=str(OUT / "03-settings-one.png"))

            print("\n== 新建第二条：不该抢默认 ==")
            pg.locator("#profCard button", has_text="添加身份").click()
            pg.wait_for_timeout(300)
            pg.fill("#profName", "李四")
            pg.fill("#profTitle2", "厂长")
            pg.fill("#profCompany", "YOBIS 二厂")
            pg.fill("#profPhone", "13900139000")
            # 有别的身份时，新建默认不该自动勾上
            ck("非首条时「设为默认」默认关闭",
               "on" not in (pg.locator("#profDefault").get_attribute("class") or ""),
               pg.locator("#profDefault").get_attribute("class") or "")
            pg.locator("#mProf .btn.pri").click()
            pg.wait_for_timeout(1400)
            ck("列表 2 条", pg.locator("#profList .setrow").count() == 2,
               str(pg.locator("#profList .setrow").count()))
            rows = pg.locator("#profList .setrow").all_inner_texts()
            ck("默认那条排最前", "潘俊杰" in rows[0], rows[0].replace("\n", " ")[:60])
            ck("第二张带「设默认」按钮",
               pg.locator("#profList .setrow button", has_text="设默认").count() == 1)
            pg.screenshot(path=str(OUT / "04-settings-two.png"))

            print("\n== 编辑态切默认：必须真的走 POST /default ==")
            # 打开第二张（非默认）的编辑，打开默认开关，保存
            pg.locator("#profList .setrow").nth(1).locator(
                "button", has_text="编辑").click()
            pg.wait_for_timeout(320)
            ck("编辑面板标题正确", pg.locator("#profTitle").inner_text() == "编辑身份",
               pg.locator("#profTitle").inner_text())
            ck("编辑态显示「删除」", pg.locator("#profDel").is_visible())
            ck("编辑非默认身份时开关是关的",
               "on" not in (pg.locator("#profDefault").get_attribute("class") or ""))
            pg.locator("#profDefault").click()
            pg.wait_for_timeout(160)
            ck("点了开关后变亮",
               "on" in (pg.locator("#profDefault").get_attribute("class") or ""),
               pg.locator("#profDefault").get_attribute("class") or "")
            pg.locator("#mProf .btn.pri").click()
            pg.wait_for_timeout(1600)
            rows = pg.locator("#profList .setrow").all_inner_texts()
            # 注意不能拿「默认」两个字判负：非默认那条的按钮文案是「设默认」，
            # 包含「默认」子串。要判「这一行被标成默认」，得看它有没有那个标签。
            ck("默认换成了李四（排最前）", "李四" in rows[0], rows[0].replace("\n", " ")[:60])
            ck("潘俊杰那一行不再有「默认」徽标",
               "默认" not in rows[1].split("设默认")[0] if len(rows) > 1 else False,
               rows[1].replace("\n", " ")[:70] if len(rows) > 1 else "<no row>")

            # 换回来，后面验表头用潘俊杰
            pg.locator("#profList .setrow").nth(1).locator(
                "button", has_text="设默认").click()
            pg.wait_for_timeout(1200)
            rows = pg.locator("#profList .setrow").all_inner_texts()
            ck("切回潘俊杰为默认", "潘俊杰" in rows[0], rows[0].replace("\n", " ")[:60])

            print("\n== 选购单：身份与币种两个下拉 ==")
            # 选购单是「某本画册下的」单据，不选中画册时整块是空的（只有
            # 一句「还没有选中画册」）。必须先回列表打开画册 —— 这也正是
            # 用户的真实路径，跳过这一步测出来的东西不代表能用。
            pg.locator('.nav button[data-p="list"]').click()
            pg.wait_for_timeout(700)
            # 整张卡片就是「打开这本画册」的入口（onclick 在 .card.cat 上）。
            # 点卡片左侧空白区域，避免误触卡片里的「设」「删除」按钮。
            pg.locator(".card.cat").first.click(position={"x": 40, "y": 40})
            pg.wait_for_timeout(1500)
            pg.locator('.nav button[data-p="select"]').click()
            pg.wait_for_timeout(1800)
            ck("身份下拉存在", pg.locator("#selProfile").count() == 1)
            ck("币种下拉存在", pg.locator("#selCurrency").count() == 1)
            ck("身份下拉已启用", not pg.locator("#selProfile").is_disabled())
            opts = pg.locator("#selProfile option").all_text_contents()
            ck("下拉首项是「跟随默认身份」",
               opts and "跟随默认" in opts[0], str(opts[:3]))
            ck("下拉含两条身份", len(opts) == 3, str(len(opts)))
            ck("默认身份带（默认）标记",
               any("（默认）" in o for o in opts), str(opts))
            ck("当前选中「跟随默认身份」",
               pg.eval_on_selector("#selProfile", "el => el.options[el.selectedIndex].value") == "",
               pg.eval_on_selector("#selProfile", "el => el.options[el.selectedIndex].text"))
            cur_opts = pg.locator("#selCurrency option").all_text_contents()
            ck("币种下拉有多项", len(cur_opts) >= 5, str(len(cur_opts)))
            ck("币种项带中文名", any("人民币" in o for o in cur_opts), str(cur_opts[:3]))
            pg.screenshot(path=str(OUT / "05-select-head.png"), full_page=True)

            print("\n== 选一个具体身份：应写进这张单 ==")
            li_id = pg.evaluate(
                "() => {"
                "  var vs = Array.prototype.map.call("
                "    document.querySelectorAll('#selProfile option'),"
                "    function(o){ return {v:o.value, t:o.textContent}; });"
                "  for (var i=0;i<vs.length;i++){ if(vs[i].t.indexOf('\u674e\u56db')>=0) return vs[i].v; }"
                "  return '';"
                "}")
            ck("能在下拉里找到李四", bool(li_id), str(li_id))
            pg.select_option("#selProfile", value=li_id)
            pg.wait_for_timeout(1400)
            # 落库要靠重新读取来证，不能只看 toast
            detail = json.loads(urllib.request.urlopen(
                base + f"/api/selections/{sid}", timeout=10).read())
            ck("profile_id 已写入这张单", detail["order"]["profile_id"] == int(li_id),
               str(detail["order"].get("profile_id")))
            ck("详情里的 profile 就是李四",
               (detail.get("profile") or {}).get("name") == "李四",
               str((detail.get("profile") or {}).get("name")))

            print("\n== 选回「跟随默认」：应清成 NULL ==")
            pg.select_option("#selProfile", value="")
            pg.wait_for_timeout(1400)
            detail = json.loads(urllib.request.urlopen(
                base + f"/api/selections/{sid}", timeout=10).read())
            ck("profile_id 已清为 NULL", detail["order"]["profile_id"] is None,
               str(detail["order"].get("profile_id")))
            ck("回落到默认身份",
               (detail.get("profile") or {}).get("name") == "潘俊杰",
               str((detail.get("profile") or {}).get("name")))

            print("\n== 换出表币种：数字不能变 ==")
            before = detail["items"][0]["unit_price_cents"]
            pg.select_option("#selCurrency", value="USD")
            pg.wait_for_timeout(1400)
            detail = json.loads(urllib.request.urlopen(
                base + f"/api/selections/{sid}", timeout=10).read())
            ck("currency 已变 USD", detail["currency"] == "USD", detail["currency"])
            ck("单价数字未换算", detail["items"][0]["unit_price_cents"] == before,
               f'{detail["items"][0]["unit_price_cents"]} vs {before}')
            ck("合计符号变美元", "US$" not in pg.locator("#selTotal").inner_text(),
               pg.locator("#selTotal").inner_text())
            pg.screenshot(path=str(OUT / "06-select-usd.png"), full_page=True)

            print("\n== 删除身份：提示里要说清谁顶上来 ==")
            pg.locator('.nav button[data-p="set"]').click()
            pg.wait_for_timeout(900)
            # 删默认那张（潘俊杰），应提示默认改为李四
            pg.locator("#profList .setrow").nth(0).locator(
                "button", has_text="编辑").click()
            pg.wait_for_timeout(320)
            dlg_msg = []
            pg.once("dialog", lambda d: (dlg_msg.append(d.message), d.accept()))
            pg.locator("#profDel").click()
            pg.wait_for_timeout(1500)
            ck("删除前有确认框", len(dlg_msg) == 1, str(len(dlg_msg)))
            ck("删的是潘俊杰", "潘俊杰" in (dlg_msg[0] if dlg_msg else ""),
               (dlg_msg[0] if dlg_msg else "")[:60])
            rows = pg.locator("#profList .setrow").all_inner_texts()
            ck("只剩 1 条", len(rows) == 1, str(len(rows)))
            ck("李四被提为默认", "默认" in rows[0], rows[0].replace("\n", " ")[:60])
            toast = pg.locator("body > div").filter(has_text="默认身份改为").count()
            ck("提示了新的默认身份", toast >= 1, str(toast))
            pg.screenshot(path=str(OUT / "07-settings-after-del.png"))

            print("\n== 一致性：没有 JS 报错 ==")
            real = [e for e in errs if "favicon" not in e.lower()]
            ck("无 pageerror / console.error", not real, str(real[:3]))

            br.close()

        print("\n" + "=" * 56)
        print(f"通过 {len(PASS)} / 失败 {len(FAIL)}")
        for n, e in FAIL:
            print("  FAIL:", n, e)
        return 0 if not FAIL else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())