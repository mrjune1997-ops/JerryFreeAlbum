"""
画册封面 / LOGO 的前端验收：真开浏览器点「设」→ 菜单 → 面板 → 上传。

为什么必须看界面
----------------
后端 39 项全过，也只能证明「接口能收字节」。用户点的那条路是
卡片「设」→ 下拉菜单 → 面板 → 文件框，这条路上任何一环脱节
（函数名写错、菜单定位跑到屏外、面板没挂上）接口测试都发现不了。

运行：python tools/verify_branding_ui.py
截图落到 build/verify_branding_ui/
"""
from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "verify_branding_ui"
DATA = OUT / "data"
PASS, FAIL = [], []


def ck(name, cond, extra=""):
    (PASS if cond else FAIL).append((name, extra))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {extra}" if extra else ""))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def png_bytes(w, h, rgba=None, transparent=False):
    from PIL import Image, ImageDraw
    if transparent:
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse([w * .08, h * .12, w * .55, h * .88], fill=(214, 40, 30, 255))
        d.text((int(w * .62), int(h * .44)), "YOBIS", fill=(30, 30, 30, 255))
    else:
        im = Image.new("RGB", (w, h), (24, 26, 32))
        d = ImageDraw.Draw(im)
        for i in range(0, w, max(1, w // 12)):
            d.line([(i, 0), (i, h)], fill=(38, 42, 52), width=max(1, w // 220))
        d.ellipse([w * .3, h * .2, w * .7, h * .8], fill=(210, 60, 40))
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


def main():
    import shutil
    if OUT.exists():
        shutil.rmtree(OUT, ignore_errors=True)
    DATA.mkdir(parents=True, exist_ok=True)
    cp = OUT / "cover.png"
    lp = OUT / "logo.png"
    cp.write_bytes(png_bytes(1800, 1200))
    lp.write_bytes(png_bytes(900, 300, transparent=True))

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
        # 建两本画册：一本用来传图，一本保持空封面做对照
        for name in ("YOBIS 汽车照明 2026", "欧美客户专册"):
            req = urllib.request.Request(
                base + "/api/albums", method="POST",
                data=json.dumps({"name": name, "base_currency": "CNY"}).encode(),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            # locale 显式设成 zh-CN：界面是「中文原文 + 运行时翻译」，
            # 浏览器默认 en-US 会让所有中文原文先被翻成英文，
            # 于是「按中文文案找按钮」的定位全部失效 —— 那是测试的事，
            # 不是产品的问题。中文环境才验得到源语言这条路。
            br = pw.chromium.launch()
            ctx = br.new_context(viewport={"width": 1440, "height": 900},
                                 device_scale_factor=2, locale="zh-CN")
            pg = ctx.new_page()
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: errs.append("console:" + m.text)
                  if m.type == "error" else None)

            pg.goto(base + "/app", wait_until="networkidle")
            pg.wait_for_timeout(1500)
            pg.screenshot(path=str(OUT / "01-list-before.png"))

            print("\n== 卡片上有「设」按钮 ==")
            n = pg.locator(".card.cat").count()
            ck("画册卡片已渲染", n == 2, f"{n} 张")
            ck("「设」按钮存在", pg.locator(".cedit").count() == 2)

            print("\n== 点「设」出新菜单（而不是直接弹设置窗）==")
            pg.locator(".cedit").first.click()
            pg.wait_for_timeout(320)
            ck("菜单可见", pg.locator("#albumMenu.on").count() == 1)
            items = pg.locator("#albumMenu button").all_text_contents()
            joined = " | ".join(x.strip().replace("\n", "") for x in items)
            # 界面走 i18n，语言由系统/设置决定 —— 断言不能钉死某个语种，
            # 否则「翻译正常工作」反而会让测试失败。这里只验结构与「四条都在」。
            ck("菜单有 4 项", len(items) == 4, joined)
            ck("菜单四项一一对应",
               all(k in joined for k in ("名称", "封面", "LOGO", "画册")), joined)
            ck("中文下显示「上传封面」等原文", "上传封面" in joined, joined)
            ck("未上传时标记为「可选」", "可选" in joined, joined)
            ck("六个新词条在 ui 词典里齐全",
               pg.evaluate(
                   "() => {"
                   "  var t = window.I18N_DATA && window.I18N_DATA.ui;"
                   "  if (!t) return 'no-data';"
                   "  var keys = ['\u4e0a\u4f20\u5c01\u9762','\u4e0a\u4f20\u54c1\u724c LOGO',"
                   "              '\u57fa\u672c\u4fe1\u606f','\u53ef\u9009',"
                   "              '\u5df2\u4e0a\u4f20','\u79fb\u9664'];"
                   "  var miss = [];"
                   "  for (var i = 0; i < keys.length; i++) {"
                   "    var ls = ['en','ru','es','pt','ar'];"
                   "    for (var j = 0; j < ls.length; j++) {"
                   "      var tb = t[ls[j]] || {};"
                   "      if (!tb[keys[i]]) miss.push(ls[j] + ':' + keys[i]);"
                   "    }"
                   "  }"
                   "  return miss.length ? miss.join(',') : 'ok';"
                   "}") == 'ok')

            box = pg.locator("#albumMenu").bounding_box()
            vp = pg.viewport_size
            inside = (box and box["x"] >= 0 and box["y"] >= 0
                      and box["x"] + box["width"] <= vp["width"]
                      and box["y"] + box["height"] <= vp["height"])
            ck("菜单完整在视口内", bool(inside), str(box))
            pg.screenshot(path=str(OUT / "02-menu-open.png"))

            print("\n== 点「上传封面」开面板 ==")
            pg.locator("#albumMenu button").nth(1).click()
            pg.wait_for_timeout(320)
            ck("面板已打开", pg.locator("#mBrand").is_visible())
            ck("标题是封面", "封面" in pg.locator("#bpTitle").inner_text())
            req = pg.locator("#bpReq").inner_text()
            ck("格式要求含 JPG", "JPG" in req, req[:60])
            ck("格式要求含 PNG", "PNG" in req)
            ck("格式要求含比例", "3:2" in req or "4:3" in req, req[:80])
            ck("格式要求含像素", "1600" in req)
            ck("标注为可选板块", "可选" in pg.locator("#bpOpt").inner_text())
            ck("空态显示「还没有上传」", "还没有上传" in pg.locator("#bpPrev").inner_text())
            ck("未上传时「移除」隐藏", not pg.locator("#bpDel").is_visible())
            pg.screenshot(path=str(OUT / "03-cover-panel-empty.png"))

            print("\n== 真上传封面 ==")
            pg.set_input_files("#bpFile", str(cp))
            pg.wait_for_timeout(2200)
            ck("预览出现 img", pg.locator("#bpPrev img").count() == 1)
            ck("预览图能真正加载（naturalWidth>0）",
               pg.eval_on_selector("#bpPrev img", "el => el.complete && el.naturalWidth > 0"))
            ck("「移除」按钮出现了", pg.locator("#bpDel").is_visible())
            hint = pg.locator("#bpPreview") if False else None
            pg.screenshot(path=str(OUT / "04-cover-uploaded.png"))
            pg.locator("#mBrand .dlg-ft .btn:not(.pri):not(.danger)").click()
            pg.wait_for_timeout(400)

            print("\n== 列表卡片显示封面图 ==")
            ck("第一张卡片有封面", pg.locator(".card.cat .cover.has-img img").count() >= 1)
            ck("第二张仍是占位图标",
               pg.locator(".card.cat .cover.has-img").count() == 1,
               f'{pg.locator(".card.cat .cover.has-img").count()} 张有封面')
            loaded = pg.eval_on_selector(
                ".card.cat .cover.has-img img",
                "el => el.complete && el.naturalWidth > 0")
            ck("卡片封面真的解码成功", loaded)
            pg.screenshot(path=str(OUT / "05-list-with-cover.png"))

            print("\n== 菜单里「上传封面」变「已上传」==")
            pg.locator(".cedit").first.click()
            pg.wait_for_timeout(300)
            tags = " | ".join(pg.locator("#albumMenu .tag").all_text_contents())
            ck("封面标记已上传", "已上传" in tags, tags)
            pg.locator("#albumMenu button").nth(2).click()
            pg.wait_for_timeout(320)

            print("\n== LOGO 面板 ==")
            ck("标题是 LOGO", "LOGO" in pg.locator("#bpTitle").inner_text())
            req2 = pg.locator("#bpReq").inner_text()
            ck("LOGO 要求提到透明", "透明" in req2, req2[:90])
            ck("LOGO 长边 1200", "1200" in req2)
            pg.set_input_files("#bpFile", str(lp))
            pg.wait_for_timeout(2200)
            ck("LOGO 预览出现", pg.locator("#bpPrev img").count() == 1)
            pg.screenshot(path=str(OUT / "06-logo-panel.png"))

            print("\n== 拒收错误格式（前端拦，不发给后端）==")
            bad = OUT / "bad.bmp"
            from PIL import Image
            Image.new("RGB", (60, 60), (1, 1, 1)).save(bad, "BMP")
            prev_before = pg.locator("#bpPrev img").count()
            pg.set_input_files("#bpFile", str(bad))
            pg.wait_for_timeout(1500)
            # toast 是运行时创建的单例浮动 div（无 id），只能读它的模块变量。
            # 别按 body > div 的 textContent 找 —— 那会连整页文案一起抓进来，
            # 页面里本来就写着「JPG 或 PNG」，断言必然假通过。
            tip = pg.evaluate(
                "() => (typeof toastEl !== 'undefined' && toastEl)"
                " ? (toastEl.textContent || '') : ''")
            ck("出现「格式/支持」类提示",
               any(k in tip for k in ("格式", "不支持", "只能", "JPG", "PNG")),
               repr(tip[:80]))
            ck("坏图没有进入预览", pg.locator("#bpPrev img").count() == prev_before,
               f"{pg.locator('#bpPrev img').count()} vs {prev_before}")

            print("\n== 移除封面 ==")
            pg.locator("#mBrand .dlg-x").click()
            pg.wait_for_timeout(300)
            pg.locator(".cedit").first.click()
            pg.wait_for_timeout(300)
            pg.locator("#albumMenu button").nth(1).click()
            pg.wait_for_timeout(350)
            pg.once("dialog", lambda d: d.accept())
            pg.locator("#bpDel").click()
            pg.wait_for_timeout(1600)
            ck("删除后回到空态", "还没有上传" in pg.locator("#bpPrev").inner_text())
            pg.locator("#mBrand .dlg-x").click()
            pg.wait_for_timeout(500)
            ck("列表卡片封面图已消失",
               pg.locator(".card.cat .cover.has-img").count() == 0,
               f'{pg.locator(".card.cat .cover.has-img").count()} 张')
            pg.screenshot(path=str(OUT / "07-after-remove.png"))

            print("\n== 暗色主题下菜单与面板可读 ==")
            pg.evaluate("setTheme('dark')")
            pg.wait_for_timeout(300)
            pg.locator(".cedit").first.click()
            pg.wait_for_timeout(350)
            ck("暗色下菜单已弹出", pg.locator("#albumMenu").is_visible())
            # 真实测量：菜单按钮的文字色与背景色不能接近，否则深底深字看不见
            ratio = pg.evaluate("""() => {
              function lum(c){
                var m = c.match(/[\\d.]+/g).slice(0,3).map(Number)
                  .map(function(v){ v/=255; return v<=.03928? v/12.92 :
                        Math.pow((v+.055)/1.055, 2.4); });
                return .2126*m[0] + .7152*m[1] + .0722*m[2];
              }
              var b = document.querySelector('#albumMenu button');
              if(!b) return -1;
              var s = getComputedStyle(b);
              var bg = s.backgroundColor;
              if(bg === 'rgba(0, 0, 0, 0)' || bg === 'transparent'){
                bg = getComputedStyle(document.querySelector('#albumMenu')).backgroundColor;
              }
              var l1 = lum(s.color), l2 = lum(bg);
              var hi = Math.max(l1,l2), lo = Math.min(l1,l2);
              return (hi + .05) / (lo + .05);
            }""")
            ck("菜单文字对比度 ≥ 3:1", ratio is not None and ratio >= 3,
               f"ratio={ratio}")
            pg.screenshot(path=str(OUT / "08-menu-dark.png"))
            pg.locator("#albumMenu button").nth(1).click()
            pg.wait_for_timeout(400)
            ck("暗色下面板已打开", pg.locator("#mBrand").is_visible())
            ck("面板标题可读（非空）",
               bool(pg.locator("#bpTitle").inner_text().strip()),
               pg.locator("#bpTitle").inner_text())
            pg.screenshot(path=str(OUT / "09-panel-dark.png"))

            print("\n== 无 JS 报错 ==")
            real = [e for e in errs if "favicon" not in e.lower()]
            ck("控制台无 error", not real, str(real[:3]))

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
    print(f"截图：{OUT}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())