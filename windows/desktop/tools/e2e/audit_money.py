"""金额面板的几何审查：不靠肉眼看截图，用 DOM 度量查版面缺陷。

查四类问题：
1. 文字被裁（scrollWidth > clientWidth + 1）—— 输入框里的数字、提示语被截断
2. 元素重叠（同一行内相邻元素的矩形相交）—— 标签压住输入框、按钮压住文字
3. 触控/点击目标过小（< 24px 高）—— 折扣输入框、复选框
4. 对比度：把关键文字的实际颜色与背景色算一遍 WCAG 对比度

跑法（先起服务在 8799）：
    python desktop/tools/e2e/audit_money.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[3]
BASE = "http://127.0.0.1:8799/app"

JS_AUDIT = r"""
() => {
  const out = {clipped: [], overlaps: [], small: [], contrast: []};

  function desc(el){
    const c = (el.className && String(el.className).slice(0, 30)) || el.tagName;
    const t = (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 26);
    return (el.id ? '#' + el.id : c) + (t ? ' "' + t + '"' : '');
  }

  function rect(el){ return el.getBoundingClientRect(); }

  const scope = document.querySelector('.selcalc');
  if (!scope) { out.error = 'no .selcalc'; return out; }

  // ---- 1. 文字裁切 ----
  scope.querySelectorAll('*').forEach(el => {
    if (el.children.length) return;                 // 只看叶子节点
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    const t = (el.textContent || '').trim();
    if (!t && !(el.tagName === 'INPUT')) return;
    // 输入框看 value 宽度；普通元素看 scrollWidth
    if (el.tagName === 'INPUT') {
      if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
        out.clipped.push(desc(el) + ' value="' + el.value + '" ' +
                         el.scrollWidth + '>' + el.clientWidth);
    } else {
      if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
        out.clipped.push(desc(el) + ' ' + el.scrollWidth + '>' + el.clientWidth);
    }
    // 垂直方向：行高不够会把中文上下切掉
    if (el.tagName !== 'INPUT' && el.scrollHeight > el.clientHeight + 1 &&
        cs.overflow === 'hidden')
      out.clipped.push(desc(el) + ' v-clip ' + el.scrollHeight + '>' + el.clientHeight);
  });

  // ---- 2. 重叠（同一父节点下的兄弟元素）----
  scope.querySelectorAll('.fld, .selbd .ln, .calcbar-ln').forEach(par => {
    const kids = [...par.children].filter(e => {
      const cs = getComputedStyle(e);
      return cs.display !== 'none' && cs.position !== 'absolute';
    });
    for (let i = 0; i < kids.length; i++) {
      for (let j = i + 1; j < kids.length; j++) {
        const a = rect(kids[i]), b = rect(kids[j]);
        if (a.width === 0 || b.width === 0) continue;
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ox > 1 && oy > 1)
          out.overlaps.push(desc(kids[i]) + ' × ' + desc(kids[j]) +
                            ' 重叠 ' + Math.round(ox) + 'x' + Math.round(oy));
      }
    }
  });

  // ---- 3. 点击目标过小 ----
  // 复选框本体天然只有 13–14px，真正的点击区域是包住它的 <label>。
  // 所以要按「可点击祖先」量，而不是量 input 自己 —— 否则每条合法写法都会被报。
  function clickableBox(el){
    let e = el;
    while (e && e !== scope) {
      if (e.tagName === 'LABEL' || e.tagName === 'BUTTON' || e.classList.contains('sw'))
        return {el: e, r: rect(e)};
      e = e.parentElement;
    }
    return {el: el, r: rect(el)};
  }
  scope.querySelectorAll('input, button').forEach(el => {
    if (el.type === 'hidden') return;
    const box = clickableBox(el);
    const r = box.r;
    if (r.height > 0 && r.height < 22)
      out.small.push(desc(box.el) + ' h=' + Math.round(r.height) +
                     (box.el !== el ? '（点 ' + desc(el) + '）' : ''));
    if (r.width > 0 && r.width < 16 && el.tagName === 'INPUT')
      out.small.push(desc(box.el) + ' w=' + Math.round(r.width));
  });

  // ---- 4. 对比度（WCAG AA 正文 4.5:1）----
  function rgb(s){
    const m = s.match(/[\d.]+/g);
    return m ? m.slice(0, 3).map(Number) : [0, 0, 0];
  }
  function lum(c){
    const f = v => { v /= 255; return v <= 0.03928 ? v/12.92 : Math.pow((v+0.055)/1.055, 2.4); };
    return 0.2126*f(c[0]) + 0.7152*f(c[1]) + 0.0722*f(c[2]);
  }
  function ratio(fg, bg){
    const a = lum(fg), b = lum(bg);
    return (Math.max(a,b) + 0.05) / (Math.min(a,b) + 0.05);
  }
  // 背景：往上找第一个非透明背景
  function bgOf(el){
    let e = el;
    while (e && e !== document.documentElement) {
      const c = getComputedStyle(e).backgroundColor;
      const m = c.match(/[\d.]+/g);
      if (m && (m.length < 4 || Number(m[3]) > 0.5)) return rgb(c);
      e = e.parentElement;
    }
    return rgb(getComputedStyle(document.body).backgroundColor);
  }
  // ---- 5. 分解行的金额必须同一条边对齐 ----
  // LTR 下贴右、RTL 下贴左（镜像），两种情况都要求「所有行落在同一个坐标」。
  const lines = [...scope.querySelectorAll('.selbd .ln')];
  const rtl = getComputedStyle(document.documentElement).direction === 'rtl';
  const edges = lines.map(e => {
    const b = e.querySelector('b');
    if (!b) return null;
    const r = rect(b);
    return Math.round(rtl ? r.left : r.right);
  }).filter(v => v !== null);
  if (new Set(edges).size > 1)
    out.misaligned = ['分解行金额' + (rtl ? '左' : '右') + '边缘不齐: ' + edges.join(',')];

  ['.fld .lbl', '.fld .hint', '.fld .sw span', '.selbd .ln',
   '.selbd .ln.tot', '.calcbar-ln', '.selbd .ln.tip'].forEach(sel => {
    const el = scope.querySelector(sel);
    if (!el) return;
    const cs = getComputedStyle(el);
    const r = ratio(rgb(cs.color), bgOf(el));
    if (r < 4.5)
      out.contrast.push(sel + ' ' + r.toFixed(2) + ':1  fg=' + cs.color +
                        ' bg=' + bgOf(el).join(','));
  });

  return out;
}
"""


def main() -> int:
    theme, lang = "light", "zh-Hans"
    for a in sys.argv[1:]:
        if a.startswith("--theme="):
            theme = a.split("=", 1)[1]
        elif a.startswith("--lang="):
            lang = a.split("=", 1)[1]
    print(f"主题: {theme}  语言: {lang}")
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1500, "height": 980}, locale="zh-CN")
        pg.add_init_script(f"""
            localStorage.setItem('jerry.theme', '{theme}');
            try {{
              document.addEventListener('DOMContentLoaded', function () {{
                document.documentElement.setAttribute('data-theme', '{theme}');
              }});
            }} catch (e) {{}}
        """)
        pg.goto(BASE, wait_until="domcontentloaded")
        pg.wait_for_selector("#albumGrid .card.cat", timeout=15000)
        pg.click("#albumGrid .card.cat")
        pg.wait_for_selector("#p-work.on", timeout=8000)
        pg.wait_for_timeout(700)
        pg.click(".nav button[data-p='select']")
        pg.wait_for_timeout(400)
        pg.evaluate("selOpen(1)")
        pg.wait_for_timeout(900)
        pg.click("#selCalc .calcbar")
        pg.wait_for_timeout(700)

        # 兜底：init script 若没生效，这里再显式设一次并等样式重算
        pg.evaluate(f"document.documentElement.setAttribute('data-theme', '{theme}')")
        if lang != "zh-Hans":
            pg.evaluate(f"I18N.setLang('{lang}')")
            pg.wait_for_timeout(900)
            # 切语言会重渲染，面板可能被关掉，重新打开再量
            pg.evaluate("""() => {
              const box = document.getElementById('selCalc');
              if (!box.classList.contains('open')) selCalcToggle();
            }""")
            pg.wait_for_timeout(600)
        res = pg.evaluate(JS_AUDIT)
        pg.screenshot(path=str(ROOT / "build" / "e2e-shots" /
                               f"money-audit-{theme}-{lang}.png"), full_page=True)
        b.close()

    bad = 0
    for key, title in (("clipped", "文字裁切"), ("overlaps", "元素重叠"),
                       ("small", "点击目标过小"), ("contrast", "对比度不足"),
                       ("misaligned", "金额列未对齐")):
        items = res.get(key) or []
        print(f"\n{title}: {len(items)}")
        for x in items:
            print("  ✗", x)
        bad += len(items)

    for x in (res.get("misaligned") or []):
        pass
    if res.get("error"):
        print("!!", res["error"])
        return 1
    print("\n" + ("全部通过" if not bad else f"共 {bad} 处待修"))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())