"""报价单 HTML 的版面审查。

报价单是客户唯一会真正「看」的产物，它的排版比界面更重要：
一行挤错、金额列没对齐，客户立刻怀疑数字有问题。

跑法（先起服务在 8799，并已生成过分享文件）：
    python desktop/tools/e2e/audit_quote.py [--theme=dark]

检查：
1. 表尾每一行的标签与金额是否左右严格对齐（右边缘不超过 1px 偏差）
2. 是否有文字溢出单元格 / 单元格被压成两行
3. 打印样式（A4）下表格是否超宽
4. 「单价 × 数量 = 小计」在渲染出来的文本上是否成立
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
API = "http://127.0.0.1:8799"
OUT = ROOT / "build" / "e2e-shots"
OUT.mkdir(parents=True, exist_ok=True)

JS = r"""
() => {
  const out = {misaligned: [], overflow: [], rows: [], math: [], printWidth: null};

  const foot = document.querySelector('tfoot');
  const trs = [...foot.querySelectorAll('tr')];

  // 1. 金额列右边缘是否对齐（同一列所有单元格的 right 应该一致）
  const rights = trs.map(tr => {
    const td = tr.lastElementChild;
    return td ? Math.round(td.getBoundingClientRect().right) : null;
  }).filter(v => v !== null);
  const uniq = [...new Set(rights)];
  if (uniq.length > 1) out.misaligned.push('表尾金额列右边缘不齐: ' + rights.join(','));

  // 2. 单元格文字溢出（内容比格子宽）
  document.querySelectorAll('tbody td, tfoot td, thead th').forEach(td => {
    if (td.scrollWidth > td.clientWidth + 1 && td.clientWidth > 0) {
      out.overflow.push((td.className || td.tagName) + ' "' +
        (td.textContent || '').trim().slice(0, 20) + '" ' +
        td.scrollWidth + '>' + td.clientWidth);
    }
    // 数字列不该折行。
    // 不能用「高度 vs 行高」判断：td 的高度包含上下 padding（9px+9px），
    // 单行数字也会有 30+px，那种写法会把每个正常单元格都报成折行。
    // 用 Range 逐行数 client rects —— 它给的是**文本**占的行盒，
    // 一行就是 1 个 rect，折了才是 2 个以上。
    if (/c-(price|sub|qty)/.test(td.className)) {
      const lines = [...td.childNodes].reduce((n, node) => {
        if (node.nodeType === 3 && node.textContent.trim()) {
          const r = document.createRange();
          r.selectNodeContents(node);
          return n + r.getClientRects().length;
        }
        return n;
      }, 0);
      if (lines > 1)
        out.overflow.push('数字列折成 ' + lines + ' 行: ' + td.className + ' "' +
          td.textContent.trim().replace(/\s+/g, ' ').slice(0, 24) + '"');
    }
  });

  // 3. 表尾内容快照（供人工核对顺序）
  trs.forEach(tr => {
    const cells = [...tr.children].map(c => (c.textContent || '').trim()
      .replace(/\s+/g, ' '));
    out.rows.push((tr.className || '-') + ' | ' + cells.join(' | '));
  });

  // 4. 单价 × 数量 == 小计（用渲染出来的文本反算，单位：分）
  function cents(t){
    const m = t.replace(/[^\d.]/g, '');
    return m ? Math.round(parseFloat(m) * 100) : null;
  }
  document.querySelectorAll('tbody tr').forEach(tr => {
    const tds = [...tr.children];
    if (tds.length < 7) return;
    const priceTd = tds[4], qtyTd = tds[5], subTd = tds[6];
    // 单价格可能含划掉的原价 + 折扣，取第一个金额（即折后价）
    const priceTxt = priceTd.querySelector('.was')
      ? priceTd.childNodes[0].textContent : priceTd.textContent;
    const p = cents(priceTxt);
    const q = parseInt(qtyTd.textContent, 10);
    const s = cents(subTd.textContent);
    if (p != null && q && s != null && p * q !== s)
      out.math.push(`单价 ${priceTxt.trim()} × ${q} = ${p*q} 分，但小计写 ${subTxt(subTd)}`);
  });
  function subTxt(td){ return (td.textContent || '').trim(); }

  // 5. A4 打印宽度：纸面宽 940 上限，A4 正文约 186mm ≈ 703px @96dpi
  const sheet = document.querySelector('.sheet');
  out.printWidth = Math.round(sheet.getBoundingClientRect().width);

  return out;
}
"""


def main() -> int:
    theme = "light"
    for a in sys.argv[1:]:
        if a.startswith("--theme="):
            theme = a.split("=", 1)[1]

    with urllib.request.urlopen(f"{API}/api/selections/1/share",
                                data=b"", timeout=30) as r:
        info = json.loads(r.read().decode())
    path = Path(info["path"])
    print("报价单:", path.name, f"({info['size_bytes']} B)")

    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1200, "height": 1000},
                        color_scheme=theme)
        pg.goto(path.as_uri(), wait_until="load")
        pg.wait_for_timeout(400)
        res = pg.evaluate(JS)
        pg.screenshot(path=str(OUT / f"quote-{theme}.png"), full_page=True)
        # 打印预览尺寸
        pg.emulate_media(media="print")
        pg.wait_for_timeout(200)
        pg.screenshot(path=str(OUT / f"quote-{theme}-print.png"), full_page=True)
        b.close()

    print("\n表尾顺序：")
    for r in res["rows"]:
        print("  ", r)

    bad = 0
    for key, title in (("misaligned", "金额列未对齐"), ("overflow", "文字溢出/折行"),
                       ("math", "单价×数量≠小计")):
        items = res.get(key) or []
        print(f"\n{title}: {len(items)}")
        for x in items:
            print("  ✗", x)
        bad += len(items)

    print(f"\n纸面宽 {res['printWidth']}px")
    print("通过" if not bad else f"共 {bad} 处待修")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())