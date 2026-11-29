"""新面板的六语言 × 两主题几何审查：引用面板 + 长图结果面板。

为什么单独写一个
---------------
audit_money.py 只看 `.selcalc`（金额计算条），audit_quote.py 只看报价单 HTML。
引用面板（#mRefs）和长图结果面板（#mCard）是后来加的，从没被度量过 ——
而它们恰恰是最容易在阿拉伯语 / 俄语下崩的两块：

  * 引用面板是左右两栏固定宽度，长译文会把「引用」按钮挤出栏外；
  * 长图面板页脚是一行「勾选框 + 三个按钮」，德语式的长译文
    （俄语 «Мои данные»、西语 «Mis datos»）会把按钮挤到换行，
    而换行本身不算错，**重叠和裁切**才是。

查四类硬缺陷（每一项都算失败）：
  1. 文字裁切：scrollWidth > clientWidth（含纵向 overflow:hidden 截断）
  2. 元素重叠：同一行内相邻兄弟元素的矩形相交
  3. 点击目标过小：按钮 / 勾选框 / 输入框任一边 < 22px
  4. 对比度不足：正文文字对实际背景 < 4.5:1

另记一项不算失败的观察：页脚按钮是否被挤成两行（能读就行，
但值得知道长译文下版式怎么变）。

跑法（自带服务起停，端口 8818）：
    python desktop/tools/e2e/audit_panels.py
    python desktop/tools/e2e/audit_panels.py --lang=ar --theme=dark
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

DATA = ROOT / "build" / "_e2e_panels"
PORT = 8818
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = ROOT / "build" / "e2e-shots"

LANGS = ["zh-Hans", "en", "ru", "es", "pt", "ar"]
THEMES = ["light", "dark"]

# 只量「当前打开的那一个对话框」。scope 传容器选择器。
JS_AUDIT = r"""
(scopeSel) => {
  const out = {clipped: [], overlaps: [], small: [], contrast: [],
               wrapped: [], misplaced: [], overflow: [], error: null};
  const scope = document.querySelector(scopeSel);
  // .mask 是 position:fixed —— 固定定位元素的 offsetParent 恒为 null，
  // 用它判断「是否可见」会永远判成没打开。只认 .on 这个类。
  if (!scope || !scope.classList.contains('on')) {
    out.error = 'not open: ' + scopeSel; return out;
  }

  const desc = (el) => {
    const c = (el.className && String(el.className).slice(0, 24)) || el.tagName;
    const t = (el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 22);
    return (el.id ? '#' + el.id : c) + (t ? ' "' + t + '"' : '');
  };
  const shown = (el) => {
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' && cs.opacity !== '0';
  };

  // 实际背景：逐级向上找第一个不透明的底色
  function bgOf(el) {
    let n = el;
    while (n && n.nodeType === 1) {
      const c = getComputedStyle(n).backgroundColor;
      const m = c.match(/rgba?\(([\d.]+),\s*([\d.]+),\s*([\d.]+)(?:,\s*([\d.]+))?\)/);
      if (m && (m[4] === undefined || parseFloat(m[4]) > 0.5))
        return [+m[1], +m[2], +m[3]];
      n = n.parentNode;
    }
    return [255, 255, 255];
  }
  function lum(rgb) {
    const f = rgb.map(v => {
      v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2];
  }
  function ratio(a, b) {
    const l1 = lum(a), l2 = lum(b);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }
  function rgb(s) {
    const m = String(s).match(/([\d.]+),\s*([\d.]+),\s*([\d.]+)/);
    return m ? [+m[1], +m[2], +m[3]] : [0, 0, 0];
  }

  // ---- 1. 裁切 + 4. 对比度（同一趟叶子遍历）----
  scope.querySelectorAll('*').forEach(el => {
    if (!shown(el)) return;
    const cs = getComputedStyle(el);
    if (el.children.length === 0) {
      const t = (el.textContent || '').trim();
      if (el.tagName === 'INPUT') {
        if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
          out.clipped.push(desc(el) + ' value="' + el.value + '"');
      } else if (t) {
        if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
          out.clipped.push(desc(el) + ' h ' + el.scrollWidth + '>' + el.clientWidth);
        if (el.scrollHeight > el.clientHeight + 1 && cs.overflow === 'hidden')
          out.clipped.push(desc(el) + ' v ' + el.scrollHeight + '>' + el.clientHeight);
        // 对比度：只量看起来是「正文」的（>=10px），更小的视为装饰
        const fs = parseFloat(cs.fontSize) || 0;
        // 自身带渐变底（.btn.pri 是 linear-gradient）时算不出真实底色，
        // 硬拿父级白底去比会得到「白字白底 1.12:1」这种假缺陷。
        if (fs >= 10 && el.offsetWidth > 0 && cs.backgroundImage === 'none') {
          const r = ratio(rgb(cs.color), bgOf(el));
          const big = fs >= 18.66 || (fs >= 14 && (cs.fontWeight === '700' ||
                                                   cs.fontWeight === 'bold'));
          if (r < (big ? 3.0 : 4.5))
            out.contrast.push(desc(el) + ' ' + r.toFixed(2) + ':1 ' + cs.color);
        }
      }
    }
  });

  // ---- 2. 重叠：页脚 / 两栏行 / 数字行 ----
  const rows = scope.querySelectorAll('.dlg-ft, .between, .refsrow, .nums, .refslist');
  rows.forEach(row => {
    const kids = Array.from(row.children).filter(shown)
      .filter(k => getComputedStyle(k).position !== 'absolute');
    for (let i = 0; i < kids.length; i++) {
      for (let j = i + 1; j < kids.length; j++) {
        const a = kids[i].getBoundingClientRect(), b = kids[j].getBoundingClientRect();
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ox > 2 && oy > 2)
          out.overlaps.push(desc(kids[i]) + ' × ' + desc(kids[j]) +
                            ' ' + ox.toFixed(0) + '×' + oy.toFixed(0));
      }
    }
  });

  // ---- 3. 点击目标 ----
  scope.querySelectorAll('button, .btn, label, input[type=checkbox], input.inp')
    .forEach(el => {
      if (!shown(el)) return;
      const r = el.getBoundingClientRect();
      // 原生勾选框只有 15px 见方，但真正能点的是包住它的 <label>：
      // 量 label 才是量用户实际的目标，量 input 只会量到一个装饰方块。
      if (el.tagName === 'INPUT' && el.type === 'checkbox') {
        const lab = el.closest('label');
        if (lab) {
          const lr = lab.getBoundingClientRect();
          if (lr.width >= 22 && lr.height >= 22) return;
        }
      }
      if (r.width < 22 || r.height < 22)
        out.small.push(desc(el) + ' ' + r.width.toFixed(0) + '×' + r.height.toFixed(0));
    });

  // ---- 内容整体溢出对话框 ----
  const dlg = scope.querySelector('.dlg');
  if (dlg && dlg.scrollWidth > dlg.clientWidth + 1)
    out.overflow.push('dlg ' + dlg.scrollWidth + '>' + dlg.clientWidth);

  // ---- 观察项：页脚按钮是否换行 ----
  const ft = scope.querySelector('.dlg-ft');
  if (ft) {
    const tops = Array.from(ft.querySelectorAll('button'))
      .filter(shown).map(b => Math.round(b.getBoundingClientRect().top));
    if (tops.length && (Math.max(...tops) - Math.min(...tops)) > 4)
      out.wrapped.push('dlg-ft 按钮分两行: ' + tops.join(','));
  }

  // ---- 5. 「贴起始边」的页脚块在 RTL 下是否镜像 ----
  // 只写物理 margin-right:auto 时，阿拉伯语下勾选框会被顶到按钮旁边，
  // 起始侧（右边）留一大片空白 —— 几何上量得出来，肉眼在截图里也看得出来。
  if (ft) {
    const starter = ft.querySelector('.ft-start');
    if (starter && shown(starter)) {
      const rtl = getComputedStyle(scope).direction === 'rtl';
      const fr = ft.getBoundingClientRect(), sr = starter.getBoundingClientRect();
      const gapStart = rtl ? (fr.right - sr.right) : (sr.left - fr.left);
      if (gapStart > 24)
        out.misplaced.push('ft-start 没贴起始边 ' + (rtl ? 'RTL' : 'LTR') +
                           ' 距边 ' + gapStart.toFixed(0) + 'px');
    }
  }

  return out;
}
"""


def seed() -> tuple[int, int]:
    """两本画册：包装盒册（被审查的那本）+ 车灯册（引用源）。

    两本都要有产品：引用面板的左栏若为空，「可引用」那一列不会渲染
    任何一行，等于漏掉最容易挤爆的那部分版式。
    """
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)
    os.environ["FREE_ALBUM_DATA"] = str(DATA)

    from server import db

    conn = db.connect()
    try:
        with db.transaction(conn):
            src = db.create_album(conn, "YOBIS 车灯画册", "CNY", 12)
            for sku, nm, cents in (
                ("FL-200", "LED投光灯 FL-200", 100000),
                ("Y220-H4", "LED前照灯 Y220", 260000),
                ("H11-FOG", "LED雾灯 H11 黄金光", 68000),
            ):
                db.create_product(conn, src, sku, name=nm,
                                  category="LED车灯", price_base_cents=cents)

            box = db.create_album(conn, "包装盒画册 2027", "CNY", 8)
            bid = db.create_product(conn, box, "BOX-A", name="天地盖礼盒 A",
                                    category="包装盒", price_base_cents=4200)
            db.set_album_kind(conn, box, "packaging")
            db.create_profile(conn, name="潘俊杰", title="Sales Director",
                              company="YOBIS Lighting Co., Ltd.",
                              phone="+86 138 0000 0000",
                              whatsapp="+86 138 0000 0000",
                              email="sales@yobis.example", is_default=True)
            # 先引用一条：右栏不能是空态，否则量不到 .refsrow
            src_pid = int(conn.execute(
                "SELECT id FROM products WHERE album_id = ? ORDER BY id LIMIT 1",
                (src,)).fetchone()["id"])
            db.add_refs(conn, box, [src_pid])
        return box, bid
    finally:
        conn.close()


def wait_health(timeout: int = 60) -> bool:
    for _ in range(timeout * 2):
        time.sleep(0.5)
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
    return False


def main() -> int:
    langs, themes = LANGS, THEMES
    for a in sys.argv[1:]:
        if a.startswith("--lang="):
            langs = [a.split("=", 1)[1]]
        elif a.startswith("--theme="):
            themes = [a.split("=", 1)[1]]

    box, bid = seed()
    SHOTS.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env["FREE_ALBUM_DATA"] = str(DATA)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--port", str(PORT), "--log-level", "warning"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    fails: list[str] = []
    notes: list[str] = []
    try:
        if not wait_health():
            print("服务没起来")
            return 1

        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            br = p.chromium.launch()
            for theme in themes:
                for lang in langs:
                    tag = f"{theme}-{lang}"
                    pg = br.new_page(viewport={"width": 1440, "height": 900},
                                     locale="zh-CN")
                    errs: list[str] = []
                    pg.on("pageerror", lambda e: errs.append(str(e)))
                    pg.add_init_script(
                        f"localStorage.setItem('jerry.theme', '{theme}');")
                    pg.goto(BASE + "/app", wait_until="domcontentloaded")
                    pg.wait_for_selector("#albumGrid .card.cat", timeout=20000)
                    # 打开包装盒画册（按名字点，避免依赖排序）
                    pg.click("#albumGrid .card.cat:has-text('包装盒画册')")
                    pg.wait_for_selector("#p-work.on", timeout=10000)
                    pg.wait_for_timeout(800)

                    pg.evaluate(
                        f"document.documentElement.setAttribute('data-theme','{theme}')")
                    if lang != "zh-Hans":
                        pg.evaluate(f"I18N.setLang('{lang}')")
                        pg.wait_for_timeout(1200)

                    # ---- 引用面板 ----
                    pg.click("#btnRefs")
                    pg.wait_for_selector("#mRefs.on", timeout=15000)
                    pg.wait_for_timeout(900)      # 两栏都靠 fetch 填
                    r1 = pg.evaluate(JS_AUDIT, "#mRefs")
                    pg.locator("#mRefs .dlg").screenshot(
                        path=str(SHOTS / f"panel-refs-{tag}.png"))
                    if r1.get("error"):
                        fails.append(f"[{tag}] refs: {r1['error']}")
                    pg.evaluate("closeDlg('mRefs')")
                    pg.wait_for_timeout(250)

                    # ---- 长图结果面板 ----
                    pg.click("#btnShareCard")
                    pg.wait_for_selector("#mCard.on", timeout=40000)
                    pg.wait_for_timeout(800)
                    r2 = pg.evaluate(JS_AUDIT, "#mCard")
                    pg.locator("#mCard .dlg").screenshot(
                        path=str(SHOTS / f"panel-card-{tag}.png"))
                    if r2.get("error"):
                        fails.append(f"[{tag}] card: {r2['error']}")
                    pg.evaluate("closeDlg('mCard')")

                    for name, res in (("refs", r1), ("card", r2)):
                        for key in ("clipped", "overlaps", "small",
                                    "contrast", "overflow", "misplaced"):
                            for x in (res.get(key) or []):
                                fails.append(f"[{tag}] {name}/{key}: {x}")
                        for x in (res.get("wrapped") or []):
                            notes.append(f"[{tag}] {name}: {x}")
                    if errs:
                        fails.append(f"[{tag}] 页面错误: {errs[:2]}")
                    pg.close()
            br.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    print(f"\n审查组合: {len(themes)} 主题 × {len(langs)} 语言")
    for n in notes:
        print("  · " + n)
    if fails:
        print(f"\n缺陷 {len(fails)} 项：")
        for f in fails[:60]:
            print("  ✗ " + f)
        if len(fails) > 60:
            print(f"  … 另有 {len(fails) - 60} 项")
        return 1
    print("\n全部通过（无裁切 / 重叠 / 小目标 / 对比度 / 溢出）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
