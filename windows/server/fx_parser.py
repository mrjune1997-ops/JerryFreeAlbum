"""
中国银行外汇牌价抓取与解析 —— 纯函数模块，不依赖 FastAPI / Streamlit。

设计要点
--------
1. 每次调用 `fetch_boc_rates()` 都会发起一次全新的 HTTP 请求，不使用任何缓存。
   调用方如需缓存，必须在自己的层显式控制。
2. 中行页面是 HTML <table>，没有公开 JSON 接口。解析依赖表头文字定位列，
   而不是硬编码列序号 —— 这样即使中行增删列，只要表头名称不变就不会错位。
3. 小币种（新台币、巴西雷亚尔、印度卢比等）中行只公布现钞价，现汇价为空。
   这是数据本身的特征，不是解析失败，因此返回 None 而非报错。
4. 解析结果包含 warnings 列表，把"缺失"和"错误"分开报告。

单位：人民币 / 100 外币
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, asdict
from typing import Optional

# requests / bs4 只在真正抓取或解析时才用到，导入放在函数内部：
# 这两个包（连同 lxml）加起来约 120ms，而桌面版启动时并不需要抓牌价 ——
# 让它们跟着 uvicorn 一起在启动路径上加载，纯粹拖慢「双击到出界面」。
# 需要时再付这笔钱，页面只是第一次刷新牌价时略慢一点。

SOURCE_URL = "https://www.boc.cn/sourcedb/whpj/"

# 中行对非浏览器 UA 会拦截，必须伪装成常规浏览器
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.boc.cn/",
}

# 表头文字 -> 内部字段名。中行表头出现过 "现汇买入价"/"现汇买入" 两种写法，用包含匹配。
COLUMN_ALIASES = {
    "货币名称": "name",
    "现汇买入": "cash_buy",
    "现钞买入": "note_buy",
    "现汇卖出": "cash_sell",
    "现钞卖出": "note_sell",
    "中行折算": "mid",
    "发布日期": "date",
    "发布时间": "time",
}

VALUE_FIELDS = ("cash_buy", "note_buy", "cash_sell", "note_sell", "mid")


class FxError(Exception):
    """抓取或解析失败的统一异常，带机器可读的 code 供前端区分处理。"""

    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


@dataclass
class FxRow:
    name: str
    cash_buy: Optional[float] = None
    note_buy: Optional[float] = None
    cash_sell: Optional[float] = None
    note_sell: Optional[float] = None
    mid: Optional[float] = None
    date: str = ""
    time: str = ""

    @property
    def ts(self) -> str:
        """中行的「发布日期」列经常已含时分秒（2026/11/17 22:30:39），
        此时「发布时间」列会重复同一段时间，需要去重。"""
        d = (self.date or "").strip()
        t = (self.time or "").strip()
        if not d:
            return t
        if not t:
            return d
        # 日期里已包含时间部分 -> 直接返回日期，避免 "…22:30:39 22:30:39"
        if re.search(r"\d{1,2}:\d{2}", d):
            return d
        return f"{d} {t}"

    @property
    def missing(self) -> list[str]:
        return [f for f in VALUE_FIELDS if getattr(self, f) is None]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ts"] = self.ts
        d["missing"] = self.missing
        return d


@dataclass
class FxSnapshot:
    rows: list[FxRow]
    fetched_at: str
    elapsed_ms: int
    source: str = SOURCE_URL
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "fetched_at": self.fetched_at,
            "elapsed_ms": self.elapsed_ms,
            "count": len(self.rows),
            "warnings": self.warnings,
            "rows": [r.to_dict() for r in self.rows],
        }


def _split_date(text: str) -> tuple[str, str]:
    """
    中行的「发布日期」列格式不稳定，实测出现过：
        2026/11/17 22:30:39   （日期时间挤在一格）
        2026/11/17            （只有日期）
    返回 (日期, 时间)，任一为空则返回空串。
    """
    s = (text or "").strip()
    if not s:
        return "", ""
    m = re.match(r"^(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s*(\d{1,2}:\d{2}(?::\d{2})?)?$", s)
    if m:
        return m.group(1), (m.group(2) or "")
    # 兜底：把含冒号的部分当作时间
    parts = s.split()
    if len(parts) >= 2:
        return parts[0], parts[1]
    return s, ""


def _to_float(text: str) -> Optional[float]:
    """把 '665.45' / '0.0361' / '' / '-' / '--' 转成 float 或 None。"""
    if text is None:
        return None
    s = str(text).strip().replace(",", "")
    if s in ("", "-", "--", "—", "N/A", "/"):
        return None
    # 有些页面会用全角句点或多余空白
    s = s.replace("．", ".").replace(" ", "")
    try:
        v = float(s)
    except ValueError:
        return None
    if v < 0 or v != v:  # 负数或 NaN
        return None
    return v


def _map_headers(header_cells: list[str]) -> dict[str, int]:
    """根据表头文字确定每一列的下标。找不到必需列就抛错。"""
    mapping: dict[str, int] = {}
    for idx, raw in enumerate(header_cells):
        text = re.sub(r"\s+", "", raw or "")
        for alias, key in COLUMN_ALIASES.items():
            if alias in text and key not in mapping:
                mapping[key] = idx
                break

    if "name" not in mapping:
        raise FxError(
            "SCHEMA_CHANGED",
            "页面结构变更：未找到「货币名称」列",
            f"识别到的表头为 {header_cells}",
        )
    if "cash_buy" not in mapping and "note_buy" not in mapping:
        raise FxError(
            "SCHEMA_CHANGED",
            "页面结构变更：未找到任何买入价列",
            f"识别到的表头为 {header_cells}",
        )
    return mapping


def parse_html(html: str) -> tuple[list[FxRow], list[str]]:
    """解析中行牌价页面 HTML，返回 (行列表, 警告列表)。"""
    from bs4 import BeautifulSoup          # 见文件头的懒加载说明

    soup = BeautifulSoup(html, "lxml")

    table = None
    for t in soup.find_all("table"):
        if "货币名称" in t.get_text():
            table = t
            break
    if table is None:
        # 常见于被风控拦截、返回验证页、或页面改版
        title = (soup.title.string if soup.title and soup.title.string else "").strip()
        raise FxError(
            "NO_TABLE",
            "未在返回内容中找到牌价表格",
            f"页面标题：{title or '(无)'}；长度 {len(html)} 字符",
        )

    trs = table.find_all("tr")
    if len(trs) < 2:
        raise FxError("EMPTY_TABLE", "牌价表格没有数据行", f"表格仅 {len(trs)} 行")

    header_cells = [c.get_text(strip=True) for c in trs[0].find_all(["th", "td"])]
    idx = _map_headers(header_cells)

    rows: list[FxRow] = []
    warnings: list[str] = []

    for tr in trs[1:]:
        cells = [c.get_text(strip=True) for c in tr.find_all("td")]
        if not cells:
            continue

        def pick(key: str) -> str:
            i = idx.get(key)
            if i is None or i >= len(cells):
                return ""
            return cells[i]

        name = pick("name").strip()
        if not name:
            continue

        row = FxRow(
            name=name,
            cash_buy=_to_float(pick("cash_buy")),
            note_buy=_to_float(pick("note_buy")),
            cash_sell=_to_float(pick("cash_sell")),
            note_sell=_to_float(pick("note_sell")),
            mid=_to_float(pick("mid")),
            date=_split_date(pick("date"))[0],
            time=_split_date(pick("date"))[1] or pick("time"),
        )

        # 五个价格全为空 -> 这一行大概率是垃圾行或解析错位
        if all(getattr(row, f) is None for f in VALUE_FIELDS):
            warnings.append(f"跳过无法解析的行：{name}")
            continue

        # 只有现钞价没有现汇价，属于中行正常行为，只记录不剔除
        if row.cash_buy is None and row.note_buy is not None:
            warnings.append(f"{name}：中行未公布现汇价，仅现钞价")

        rows.append(row)

    if not rows:
        raise FxError("NO_ROWS", "解析后没有任何有效币种", f"原始行数 {len(trs) - 1}")

    return rows, warnings


def fetch_boc_rates(timeout: float = 15.0) -> FxSnapshot:
    """
    发起一次全新的实时请求并解析。绝不使用缓存。

    抛出 FxError，code 取值：
      NETWORK     网络层失败（DNS、连接超时、TLS、连接被重置）
      HTTP_ERROR  服务器返回 4xx / 5xx
      BLOCKED     疑似被风控拦截（返回 403、验证页、极小页面）
      NO_TABLE    页面里找不到牌价表格（多半是改版）
      EMPTY_TABLE 表格存在但没有数据行
      SCHEMA_CHANGED 表头列名对不上
      NO_ROWS     解析后无有效数据
    """
    t0 = time.perf_counter()

    import requests                        # 见文件头的懒加载说明
    try:
        resp = requests.get(SOURCE_URL, headers=HEADERS, timeout=timeout, allow_redirects=True)
    except requests.exceptions.SSLError as e:
        raise FxError("NETWORK", "TLS 握手失败", str(e)) from e
    except requests.exceptions.Timeout as e:
        raise FxError("NETWORK", f"请求超时（{timeout:.0f} 秒）", str(e)) from e
    except requests.exceptions.ConnectionError as e:
        raise FxError("NETWORK", "无法连接到 www.boc.cn", str(e)) from e
    except requests.exceptions.RequestException as e:
        raise FxError("NETWORK", "网络请求失败", str(e)) from e

    if resp.status_code != 200:
        raise FxError(
            "HTTP_ERROR",
            f"服务器返回 {resp.status_code}",
            f"Content-Type: {resp.headers.get('Content-Type', '')}",
        )

    # 中行有时用 GBK，requests 的自动猜测会失败，显式处理
    if resp.encoding is None or resp.encoding.lower() in ("iso-8859-1",):
        resp.encoding = resp.apparent_encoding or "utf-8"
    html = resp.text

    if len(html) < 3000 and "货币名称" not in html:
        raise FxError(
            "BLOCKED",
            "返回内容异常短，疑似被风控拦截",
            f"长度 {len(html)} 字符",
        )

    rows, warnings = parse_html(html)
    elapsed = int((time.perf_counter() - t0) * 1000)

    ts = ""
    for r in rows:
        if r.ts:
            ts = r.ts
            break

    return FxSnapshot(
        rows=rows,
        fetched_at=ts or time.strftime("%Y-%m-%d %H:%M:%S"),
        elapsed_ms=elapsed,
        warnings=warnings,
    )


if __name__ == "__main__":
    snap = fetch_boc_rates()
    d = snap.to_dict()
    print(f"抓取成功：{d['count']} 个币种，耗时 {d['elapsed_ms']} ms，牌价时间 {d['fetched_at']}")
    print(f"警告 {len(d['warnings'])} 条")
    for w in d["warnings"][:5]:
        print("  -", w)
    print()
    print(f"{'货币':<12}{'现汇买入':>10}{'现钞买入':>10}{'现汇卖出':>10}{'现钞卖出':>10}{'折算价':>10}")
    for r in d["rows"][:6]:
        def f(v):
            return "—" if v is None else f"{v:.4f}"
        print(f"{r['name']:<12}{f(r['cash_buy']):>10}{f(r['note_buy']):>10}"
              f"{f(r['cash_sell']):>10}{f(r['note_sell']):>10}{f(r['mid']):>10}")
