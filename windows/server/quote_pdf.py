"""Print the existing self-contained quotation HTML using the installed Edge engine."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from . import quote


def browser_executable():
    candidates = []
    for root in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
        if root:
            candidates.extend([Path(root) / "Microsoft/Edge/Application/msedge.exe",
                               Path(root) / "Google/Chrome/Application/chrome.exe"])
    return next((p for p in candidates if p.is_file()), None)


def build(conn, selection_id, out_root=None, lang=None):
    result = quote.build(conn, selection_id, out_root=out_root, lang=lang)
    browser = browser_executable()
    if browser is None:
        raise quote.QuoteError("PDF_ENGINE_MISSING", "未找到 Edge 或 Chrome，请打开 HTML 报价单并选择打印 / 另存为 PDF")
    source = Path(result["path"]).resolve()
    target = source.with_suffix(".pdf")
    with tempfile.TemporaryDirectory(prefix="jfa-pdf-") as work:
        pending = Path(work) / "quotation.pdf"
        cmd = [str(browser), "--headless", "--disable-gpu", "--no-first-run", "--disable-extensions",
               "--disable-background-networking", "--no-pdf-header-footer", "--allow-file-access-from-files",
               "--run-all-compositor-stages-before-draw", "--virtual-time-budget=1200",
               f"--user-data-dir={Path(work) / 'profile'}", f"--print-to-pdf={pending}", source.as_uri()]
        try:
            completed = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise quote.QuoteError("PDF_TIMEOUT", "PDF 生成超时，请重试或从 HTML 报价单打印") from exc
        if completed.returncode or not pending.is_file() or pending.stat().st_size < 100:
            raise quote.QuoteError("PDF_FAILED", "PDF 生成失败，请重试或从 HTML 报价单打印")
        target.write_bytes(pending.read_bytes())
    return {**result, "path": str(target), "filename": target.name, "size_bytes": target.stat().st_size}
