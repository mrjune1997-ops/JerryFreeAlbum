"""
身份弹窗（含 PI 条款与收款信息）的六语言 × 两主题审查。

为什么单独一个脚本
------------------
`audit_panels.py` 只覆盖 `#mRefs` 与 `#mCard` 两个面板。身份弹窗是
「出单子前一定会打开」的那一个 —— 里面的账号填错一位，钱就到不了。
而它恰好也是最容易被漏掉的地方：改 `.fld .fl` 这种全局样式时，
没人会想起「设置页里还有个 400px 高的弹窗」。

这条脚本就是那次教训的产物：新加的 PI 标签用了 --text-2 达标，
而相邻的六个老标签还是 --text-3，在白底只有 2.92:1，连 AA 的一半都不到。

检查项
------
- 标签被裁（scrollWidth > clientWidth）
- 输入框溢出弹窗边界
- 对比度（AA 4.5:1 / 大字 3:1）
- 分组标题存在（PI 分组没渲染出来 = 用户根本填不了账户）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(r"G:/画册/windows")
sys.path.insert(0, str(ROOT))

DATA = ROOT / "build" / "_e2e_prof"
PORT = 8825
BASE = f"http://127.0.0.1:{PORT}"

THEMES = ("light", "dark")
LANGS = ("zh-Hans", "en", "ru", "es", "pt", "ar")

#: 页面内审查脚本。返回四个数组，全空才算通过。
JS = r"""() => {
  const out = {clipped: [], overflow: [], contrast: [], missing: []};
  const dlg = document.querySelector('#mProf .dlg');
  if (!dlg) { out.missing.push('mProf 未打开'); return out; }

  // 1. 标签被裁
  dlg.querySelectorAll('.fl, .profsec-hd, .tiny, .t, .d').forEach(el => {
    if (!el.offsetParent) return;
    if (el.scrollWidth > el.clientWidth + 1)
      out.clipped.push((el.className || el.tagName) + ': '
                       + el.textContent.trim().slice(0, 26));
  });

  // 2. 输入框溢出
  const box = dlg.getBoundingClientRect();
  dlg.querySelectorAll('.inp, .switch, button').forEach(el => {
    if (!el.offsetParent) return;
    const r = el.getBoundingClientRect();
    if (r.right > box.right + 1 || r.left < box.left - 1)
      out.overflow.push((el.id || el.className || el.tagName) + ' '
                        + Math.round(r.left) + '..' + Math.round(r.right));
  });

  // 3. 对比度
  const parse = c => { const m = (c || '').match(/\d+(\.\d+)?/g);
                       return m ? m.slice(0, 3).map(Number) : null; };
  const lum = rgb => {
    const f = rgb.map(v => { v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2];
  };
  // 往上找到第一个不透明的背景：弹窗是实体面，中途会经过透明容器
  const bgOf = el => {
    let n = el;
    while (n && n !== document.documentElement) {
      const m = (getComputedStyle(n).backgroundColor || '').match(/rgba?\(([^)]+)\)/);
      if (m) {
        const p = m[1].split(',').map(Number);
        if (p.length < 4 || p[3] > 0.5) return p.slice(0, 3);
      }
      n = n.parentElement;
    }
    return [255, 255, 255];
  };
  dlg.querySelectorAll('.fl, .profsec-hd, .tiny, .t, .d').forEach(el => {
    if (!el.offsetParent) return;
    const cs = getComputedStyle(el);
    const fs = parseFloat(cs.fontSize) || 0;
    if (fs < 9) return;                      // 更小的视为装饰
    const c = parse(cs.color);
    if (!c) return;
    const L1 = lum(c), L2 = lum(bgOf(el));
    const r = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const bold = cs.fontWeight === '700' || cs.fontWeight === 'bold';
    const big = fs >= 18.66 || (fs >= 14 && bold);
    if (r < (big ? 3.0 : 4.5))
      out.contrast.push(el.textContent.trim().slice(0, 24)
                        + ' ' + r.toFixed(2) + ':1 ' + cs.color);
  });

  // 4. PI 分组必须在（没渲染出来 = 用户填不了账户）
  if (!dlg.querySelector('.profsec')) out.missing.push('PI 分组缺失');
  ['profPayTerms', 'profBankName', 'profBankAcc', 'profBankSwift'].forEach(id => {
    if (!dlg.querySelector('#' + id)) out.missing.push('缺 #' + id);
  });

  return out;
}"""


def _start() -> subprocess.Popen:
    if DATA.exists():
        import shutil
        shutil.rmtree(DATA)
    DATA.mkdir(parents=True)
    env = dict(os.environ)
    env["FREE_ALBUM_DATA"] = str(DATA)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.fx_api:app",
         "--port", str(PORT), "--log-level", "warning"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(80):
        time.sleep(0.5)
        try:
            urllib.request.urlopen(BASE + "/api/health", timeout=2)
            return proc
        except Exception:
            continue
    proc.terminate()
    raise RuntimeError("服务没起来")


def _seed() -> None:
    """
    建一本画册 + 一条填满的身份。

    画册是为了让列表页有卡片可等（`#albumGrid .card.cat`）——
    空库时那个选择器永远等不到，脚本会卡在超时上，而报错看起来像
    「界面没渲染」，实际只是没数据。身份是为了让弹窗里的输入框有真内容，
    否则量不出折行与对比度。
    """

    def call(path: str, body: dict) -> None:
        req = urllib.request.Request(
            BASE + path, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=30).read()

    call("/api/albums", {"name": "YOBIS 2027 车灯目录",
                         "base_currency": "USD", "rule_percent": 15})
    call("/api/profiles", {
        "name": "潘俊杰", "title": "Sales Director",
        "company": "YOBIS Lighting Co., Ltd.",
        "phone": "+86 138 0000 0000", "whatsapp": "+86 138 0000 0000",
        "email": "sales@yobis.com",
        "pay_terms": "30% deposit by T/T, balance before shipment",
        "lead_time": "15 days after deposit received",
        "validity": "30 days from issue",
        "bank_name": "Bank of China, Shenzhen Branch",
        "bank_account": "7623 4500 1122 3344",
        "bank_account_name": "YOBIS Lighting Co., Ltd.",
        "bank_swift": "BKCHCNBJ45A", "is_default": True,
    })


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--theme", choices=THEMES + ("all",), default="all")
    ap.add_argument("--lang", default="all")
    args = ap.parse_args()

    themes = THEMES if args.theme == "all" else (args.theme,)
    langs = LANGS if args.lang == "all" else (args.lang,)

    from playwright.sync_api import sync_playwright

    proc = _start()
    fails: list[str] = []
    shots = ROOT / "build" / "e2e-shots"
    shots.mkdir(parents=True, exist_ok=True)
    try:
        _seed()
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for theme in themes:
                for lang in langs:
                    pg = b.new_page(viewport={"width": 1440, "height": 900})
                    pg.goto(BASE + "/app", wait_until="domcontentloaded")
                    pg.wait_for_selector("#albumGrid .card.cat", timeout=25000)
                    # 走真实点击：go() 不是公开入口
                    pg.click(".nav button[data-p='set']")
                    pg.wait_for_selector("#p-set.on", timeout=8000)
                    if theme == "dark":
                        pg.evaluate("setTheme('dark')")
                        pg.wait_for_timeout(350)
                    if lang != "zh-Hans":
                        pg.evaluate(f"I18N.setLang('{lang}')")
                        pg.wait_for_timeout(800)
                    pg.click("#profList button[onclick^='openProfile']")
                    pg.wait_for_selector("#mProf.on", timeout=8000)
                    pg.wait_for_timeout(350)

                    r = pg.evaluate(JS)
                    tag = f"{theme}/{lang}"
                    bad = {k: v for k, v in r.items() if v}
                    if bad:
                        fails.append(tag)
                        print(f"  FAIL {tag}")
                        for k, v in bad.items():
                            for item in v[:6]:
                                print(f"        {k}: {item}")
                    else:
                        print(f"  OK   {tag}")

                    pg.screenshot(path=str(shots / f"prof-{theme}-{lang}.png"))
                    pg.close()
            b.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    print()
    if fails:
        print(f"FAILED {len(fails)}: " + ", ".join(fails))
        return 1
    print(f"全部通过（{len(themes)} 主题 × {len(langs)} 语言）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
