"""打包后验证：语言包与切换在真实 EXE 里是否可用。

为什么不在 dev 服务上验：开发态读的是工程里的 prototype/，
而 EXE 读的是 dist 里那份拷贝（或 _internal 里的兜底）。两者不是同一份文件，
「文件拷漏了」这类问题只有对着成品跑才能发现。
"""

import sys
from playwright.sync_api import sync_playwright

base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8744/app"
errs = []

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("c:" + m.text) if m.type == "error" else None)
    pg.goto(base, wait_until="domcontentloaded")
    # 不能用 networkidle：首页会去抓汇率牌价，外网不通时这个请求会一直挂着，
    # 页面永远到不了 idle，验证脚本就先超时了 —— 而我们关心的是界面，不是汇率。
    pg.wait_for_selector(".nav button[data-p='list']", timeout=20000)
    pg.wait_for_timeout(900)

    print("I18N ready:", pg.evaluate("!!(window.I18N && I18N.ready)"))
    print("langs:", pg.evaluate("I18N.langs.join(',')"))
    print("zh:", pg.inner_text(".nav button[data-p='list']"))

    for code in ("ru", "ar", "pt"):
        pg.click("#langBtn")
        pg.wait_for_timeout(220)
        pg.click(f"#langMenu .lang-it[data-l='{code}']")
        pg.wait_for_timeout(900)
        print(code, "->", pg.inner_text(".nav button[data-p='list']"),
              "| dir:", pg.get_attribute("html", "dir"))

    # 切回中文，确认能还原（不是把译文再翻一遍）
    pg.click("#langBtn")
    pg.wait_for_timeout(220)
    pg.click("#langMenu .lang-it[data-l='zh-Hans']")
    pg.wait_for_timeout(900)
    print("back zh:", pg.inner_text(".nav button[data-p='list']"))
    b.close()

print("errors:", errs[:5])
