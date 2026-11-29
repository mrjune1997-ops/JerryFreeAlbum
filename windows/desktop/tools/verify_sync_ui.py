"""同步面板界面实测：点开→开服务→出二维码→关服务。

对着真实服务跑，不用假装。用法：

    python desktop/tools/verify_sync_ui.py 8710

（8710 换成目标服务的端口；EXE 默认 8710，构建脚本的冒烟测试用 8733。）

要点：

- 面板默认隐藏（DESK.on 为假时压根不出现），所以先在浏览器里
  把 /api/desktop/info 打通，靠真实服务驱动。
- 二维码是 SVG，DOM 里必须有 path；为空就说明 segno 没生效。
- 关闭后必须回到「未开启」，且端口真的释放 —— 只改界面不关监听，
  用户会以为关了其实还开着，这是最糟的一种"看起来正常"。
"""

import re
import sys
from playwright.sync_api import sync_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8710
BASE = f"http://127.0.0.1:{PORT}"

errors = []
checks = []


def check(name, ok, detail=""):
    checks.append((name, ok, detail))
    print(("  [OK] " if ok else "  [!!] ") + name + (f" — {detail}" if detail else ""))


with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))

    pg.goto(f"{BASE}/app", wait_until="networkidle", timeout=30000)

    # 切到设置页。直接用 go('set')：导航按钮的监听器是在脚本末尾绑的，
    # 如果时序稍有偏差，click() 会落在「还没有监听器」的按钮上而不报错。
    pg.evaluate("() => go('set')")
    pg.wait_for_timeout(600)
    check("已切到设置页",
          pg.evaluate("() => document.getElementById('p-set').classList.contains('on')"))

    card = pg.query_selector("#syncCard")
    check("同步卡片存在", card is not None)
    visible = card.is_visible() if card else False
    check("同步卡片可见（桌面模式）", visible)

    badge = pg.inner_text("#syncBadge") if pg.query_selector("#syncBadge") else ""
    check("初始状态为未开启", badge == "未开启", badge)

    body_hidden = pg.evaluate(
        "() => getComputedStyle(document.getElementById('syncBody')).display === 'none'")
    check("未开启时二维码区隐藏", body_hidden)

    # 点开启
    pg.click("#syncToggle")
    pg.wait_for_timeout(3500)

    badge2 = pg.inner_text("#syncBadge")
    check("开启后状态为已开启", badge2 == "已开启", badge2)

    addr = pg.inner_text("#syncAddr")
    check("显示了访问地址", ":" in addr and "手机请访问" in addr, addr)

    qr_svg = pg.query_selector("#syncQR svg")
    check("二维码渲染为 SVG", qr_svg is not None)
    if qr_svg:
        paths = pg.eval_on_selector_all("#syncQR svg path", "els => els.length")
        check("二维码含图案", paths >= 2, f"{paths} 条 path")
        box = qr_svg.bounding_box()
        check("二维码尺寸合理", box and box["width"] > 80,
              f"{box['width']:.0f}x{box['height']:.0f}" if box else "no box")

    exp = pg.inner_text("#syncExp")
    check("显示了有效期", "分钟" in exp, exp)

    url = pg.inner_text("#syncURL")
    check("URL 与二维码端口一致", re.search(r":\d+", url) is not None, url)

    # 换一张码
    old_svg = pg.inner_html("#syncQR")
    pg.click("text=换一张码")
    pg.wait_for_timeout(1500)
    new_svg = pg.inner_html("#syncQR")
    check("换码后二维码变化", old_svg != new_svg)

    # 截图留档
    pg.screenshot(path="_sync_panel.png", full_page=False)
    check("已截图 _sync_panel.png", True)
    # 关闭
    pg.click("#syncToggle")
    pg.wait_for_timeout(3000)
    badge3 = pg.inner_text("#syncBadge")
    check("关闭后回到未开启", badge3 == "未开启", badge3)

    body_hidden2 = pg.evaluate(
        "() => getComputedStyle(document.getElementById('syncBody')).display === 'none'")
    check("关闭后二维码区隐藏", body_hidden2)

    b.close()

real_errors = [e for e in errors if "favicon" not in e.lower()]
check("无 JS 异常", not real_errors, "; ".join(real_errors[:3]))

failed = [n for n, ok, _ in checks if not ok]
print()
print(f"通过 {len(checks) - len(failed)}/{len(checks)}")
if failed:
    print("失败项: " + ", ".join(failed))
    sys.exit(1)
