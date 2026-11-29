"""打开生成的报价单 html，截一张客户视角的图，并校验打印样式。

用法：先跑过 shot.py（它会生成一份报价单），再
    python desktop\\tools\\e2e\\quote_shot.py
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
SEL_DIR = ROOT / "build" / "_e2e" / "selections"
OUT = ROOT / "build" / "e2e-shots"
OUT.mkdir(parents=True, exist_ok=True)

hits = sorted(SEL_DIR.glob("*.html"))
if not hits:
    raise SystemExit(f"没找到报价单，先跑 shot.py：{SEL_DIR}")

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1100, "height": 1000})
    pg.goto(hits[-1].as_uri(), wait_until="load")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(OUT / "09-quote.png"), full_page=True)
    # 打印时工具栏必须隐藏、纸面必须去阴影，否则打印出来带着按钮和灰底
    pg.emulate_media(media="print")
    print("print toolbar:", pg.evaluate(
        "getComputedStyle(document.querySelector('.toolbar')).display"))
    print("print shadow:", pg.evaluate(
        "getComputedStyle(document.querySelector('.sheet')).boxShadow"))
    b.close()
print(OUT / "09-quote.png")
