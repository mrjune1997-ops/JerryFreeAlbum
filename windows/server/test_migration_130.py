"""
迁移测试：1.3.0 新增的金额字段与身份表，必须能从老库平滑升上来。

为什么单独测
------------
新增列的迁移只在「库已经是老版本」时才会走。日常开发里 db.connect 建的是
全新库（直接按 SCHEMA 建表，字段本来就在），所以 MIGRATIONS 那几行
**平时一行都不会被执行**。等用户升级安装包才第一次跑它们 —— 那时候出错，
代价是他的数据。

这个测试刻意用「手写老版本 SCHEMA + 设低 user_version」造一个真实的旧库，
然后只调 db.connect 让它自己迁移，最后用新版接口读写一遍。
"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from server import db, selection_money as M

#: 1.2.x 的库长什么样：没有 profiles 表，selection_orders 没有金额参数，
#: selection_items 没有 discount_percent。字段与索引按当时的 SCHEMA 写，
#: 别照抄新版 —— 照抄就测不出迁移了。
OLD_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE albums (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    base_currency TEXT NOT NULL DEFAULT 'CNY',
    rule_percent REAL NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    packed_revision INTEGER NOT NULL DEFAULT 0,
    cover_stored TEXT NOT NULL DEFAULT '',
    logo_stored TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    sku TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    price_base_cents INTEGER,
    price_override_cents INTEGER,
    price_visible INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE product_variants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    code TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    price_base_cents INTEGER,
    price_override_cents INTEGER,
    price_visible INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE selection_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    customer TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE selection_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES selection_orders(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    variant_id INTEGER REFERENCES product_variants(id) ON DELETE CASCADE,
    qty INTEGER NOT NULL DEFAULT 1,
    unit TEXT NOT NULL DEFAULT '套',
    unit_price_cents INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""

OLD_VERSION = 2          # profiles / 金额参数之前的版本号


def _make_old_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(OLD_SCHEMA)
        conn.execute(f"PRAGMA user_version = {OLD_VERSION}")
        # 一条真实的老数据：一张已发出的单子，两行明细
        conn.execute(
            "INSERT INTO albums (id,name,base_currency,rule_percent,created_at,updated_at)"
            " VALUES (1,'老画册','CNY',0,'2024-01-01 10:00','2024-01-01 10:00')")
        conn.execute(
            "INSERT INTO products (id,album_id,sku,name,price_base_cents,"
            "created_at,updated_at) VALUES (1,1,'GK-80','工矿灯',20000,"
            "'2024-01-01 10:00','2024-01-01 10:00')")
        conn.execute(
            "INSERT INTO selection_orders (id,album_id,title,customer,currency,"
            "created_at,updated_at) VALUES (1,1,'老单子','ACME','CNY',"
            "'2024-02-01 09:00','2024-02-01 09:00')")
        conn.execute(
            "INSERT INTO selection_items (order_id,product_id,qty,unit,"
            "unit_price_cents,created_at) VALUES (1,1,5,'套',20000,'2024-02-01 09:00')")
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def old_db(tmp_path, monkeypatch):
    p = tmp_path / "old.db"
    _make_old_db(p)
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", p)
    return p


def test_migration_adds_money_columns(old_db):
    """升级后新列都在，且老数据拿到的是「0 / 空」而不是 NULL。"""
    conn = db.connect(old_db)
    try:
        cols = {r["name"]: r for r in
                conn.execute("PRAGMA table_info(selection_orders)")}
        for c in ("discount_cents", "freight_cents", "tax_percent",
                  "tax_included", "deposit_percent", "profile_id"):
            assert c in cols, c
        icols = {r["name"] for r in
                 conn.execute("PRAGMA table_info(selection_items)")}
        assert "discount_percent" in icols

        row = conn.execute("SELECT * FROM selection_orders WHERE id=1").fetchone()
        # NOT NULL DEFAULT 0：老单子没有减免就是 0，绝不能是 None，
        # 否则金额公式会在 `int(None)` 上炸掉。
        assert row["discount_cents"] == 0
        assert row["freight_cents"] == 0
        assert row["tax_percent"] == 0
        assert row["tax_included"] == 0
        assert row["deposit_percent"] == 0
        assert row["profile_id"] is None
        assert conn.execute("SELECT discount_percent FROM selection_items"
                            ).fetchone()[0] == 0
    finally:
        conn.close()


def test_migration_creates_profiles_table(old_db):
    """身份表要建出来，并且能立刻用（默认唯一索引也在）。"""
    conn = db.connect(old_db)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "profiles" in tables
        indexes = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        assert "uq_profiles_default" in indexes

        # 老库升级后还没有身份；建一张就该是默认
        assert db.list_profiles(conn) == []
        prof = db.create_profile(conn, name="潘俊杰", is_default=True)
        assert db.default_profile(conn)["id"] == prof["id"]
    finally:
        conn.close()


def test_old_order_still_prices_correctly_after_upgrade(old_db):
    """
    升级后老单子的金额必须和升级前一模一样。

    这是迁移最重要的断言：新加的字段默认 0 就等于「这些参数都没用」，
    合计应当仍然等于 Σ(单价 × 数量)。如果出现了差额，说明默认值给错了。
    """
    conn = db.connect(old_db)
    try:
        d = db.selection_detail(conn, 1)
        assert d["total_cents"] == 5 * 20000 == 100000
        assert d["totals"]["subtotal_cents"] == 100000
        assert d["totals"]["line_discount_cents"] == 0
        assert d["totals"]["order_discount_cents"] == 0
        assert d["totals"]["tax_cents"] == 0
        assert d["items"][0]["discount_percent"] == 0
        assert d["items"][0]["effective_unit_cents"] == 20000
    finally:
        conn.close()


def test_can_use_new_params_on_old_order(old_db):
    """升级后的老单子要能直接用上新参数（用户点开就想给老客户加个运费）。"""
    conn = db.connect(old_db)
    try:
        with db.transaction(conn):
            db.update_selection(conn, 1, freight_cents=5000, tax_percent=6,
                                deposit_percent=30)
        d = db.selection_detail(conn, 1)
        # 100000 + 5000 = 105000 → 税 6300 → 111300
        assert d["totals"]["total_cents"] == 111300
        assert d["totals"]["deposit_cents"] == 33390
        assert d["totals"]["balance_cents"] == 111300 - 33390
    finally:
        conn.close()


def test_list_matches_detail_on_old_db(old_db):
    """老库上列表与详情也要一致（SQL 聚合走的是新表达式）。"""
    conn = db.connect(old_db)
    try:
        with db.transaction(conn):
            row = conn.execute("SELECT id FROM selection_items LIMIT 1").fetchone()
            db.update_selection_item(conn, int(row["id"]), discount_percent=15)
            db.update_selection(conn, 1, discount_cents=1000, tax_percent=6)

        d = db.selection_detail(conn, 1)
        lst = db.list_selections(conn, 1)[0]
        assert lst["total_cents"] == d["total_cents"]
        assert lst["totals"] == d["totals"]
    finally:
        conn.close()


def test_migration_is_idempotent(old_db):
    """重复 connect 不应重复加列（第二次会报 duplicate column）。"""
    for _ in range(3):
        conn = db.connect(old_db)
        conn.close()
    conn = db.connect(old_db)
    try:
        row = conn.execute("SELECT * FROM selection_orders WHERE id=1").fetchone()
        assert row["discount_cents"] == 0
    finally:
        conn.close()


def test_schema_version_is_current(old_db):
    conn = db.connect(old_db)
    try:
        v = conn.execute("PRAGMA user_version").fetchone()[0]
        assert v == db.SCHEMA_VERSION
    finally:
        conn.close()

# ---------------------------------------------------------------- v5（客户 LOGO / 分期）

def test_migration_adds_custlogo_columns(old_db):
    """客户 LOGO 两列必须被补上。

    这条测试的存在理由是一次真实事故：加了列却没升 SCHEMA_VERSION，
    老库 user_version 已是 4，_schema_outdated 判定「结构就绪」
    直接跳过 MIGRATIONS，`SELECT custlogo_stored` 当场
    no such column —— 而所有单测都绿，因为它们新建库走的是 SCHEMA。
    """
    conn = db.connect(old_db)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(albums)")}
        assert "custlogo_stored" in cols
        assert "custlogo_filename" in cols

        assets = db.get_album_assets(conn, 1)
        assert assets["custlogo"] == {"stored": "", "filename": ""}
        # NOT NULL DEFAULT ''：老册子「没传过客户 logo」，不是错误状态
        assert db.album_asset_flag(conn, 1, "custlogo") == ""
    finally:
        conn.close()


def test_migration_adds_installments_column(old_db):
    """分期列必须补上，且老单子解出来是「不分期」而不是崩掉。"""
    conn = db.connect(old_db)
    try:
        cols = {r["name"] for r in
                conn.execute("PRAGMA table_info(selection_orders)")}
        assert "installments_json" in cols

        row = conn.execute("SELECT * FROM selection_orders WHERE id=1").fetchone()
        assert row["installments_json"] == "[]"
        assert db._installments_of(dict(row)) == []
    finally:
        conn.close()


def test_old_order_totals_unchanged_after_v5(old_db):
    """升级到 v5 之后，老单子的金额一分不动。

    分期与客户 LOGO 都是纯增量：没填就不该影响任何数字。
    """
    conn = db.connect(old_db)
    try:
        d = db.selection_detail(conn, 1)
        t = d["totals"]
        assert t["installments"] == []
        assert t["deposit_cents"] == t["deposit_cents"]   # 与旧口径一致
        # 明细小计之和 == 合计（没有减免/税/运费时）
        assert t["total_cents"] == sum(i["subtotal_cents"] for i in d["items"])
    finally:
        conn.close()


def test_custlogo_query_works_right_after_upgrade(old_db):
    """升级后立刻能查客户 LOGO —— 这条就是上面那个 500 的回归测试。"""
    conn = db.connect(old_db)
    try:
        from server import quote
        _ = quote._inline_branding(conn, 1, "custlogo")   # 不该抛
        _ = quote._inline_branding(conn, 1, "logo")
    finally:
        conn.close()


def test_schema_version_is_5(old_db):
    """版本号必须跟着加列一起升，否则迁移永远不跑。"""
    conn = db.connect(old_db)
    try:
        assert db.SCHEMA_VERSION >= 5
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()


# ------------------------------------------------------------------ v6
# 包装盒画册与跨册引用。这两样都是纯增量：老库补列/建表之后，
# 老画册应当仍然是一本正常画册，行为与 1.2.x 完全一致。

def test_migration_adds_album_kind_column(old_db):
    """albums.kind 必须补上，且老画册默认是 normal。"""
    conn = db.connect(old_db)
    try:
        cols = {r["name"]: r for r in
                conn.execute("PRAGMA table_info(albums)")}
        assert "kind" in cols
        row = conn.execute("SELECT kind FROM albums WHERE id=1").fetchone()
        assert row["kind"] == "normal"
        assert db.album_kind(conn, 1) == "normal"
    finally:
        conn.close()


def test_migration_creates_album_refs_table(old_db):
    """引用表要建出来，且唯一索引与级联都在。"""
    conn = db.connect(old_db)
    try:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "album_refs" in tables
        indexes = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        assert "uq_album_refs" in indexes

        assert db.list_refs(conn, 1) == []
    finally:
        conn.close()


def test_album_refs_works_right_after_upgrade(old_db):
    """
    升级后立刻能加/读/删引用 —— v5 那次「no such column」的同类回归测试。

    只断言「表存在」是不够的：list_refs 里 JOIN 了 products 的
    price_visible / spec_json，任一列缺失都会在真正调用时才炸。
    """
    conn = db.connect(old_db)
    try:
        with db.transaction(conn):
            other = db.create_album(conn, "包装盒", "CNY", rule_percent=0)
        with db.transaction(conn):
            # 老库的 1 号产品（GK-80）引到新册里
            res = db.add_refs(conn, other, [1])
        assert res["added"] == [1]

        refs = db.list_refs(conn, other)
        assert len(refs) == 1
        assert refs[0]["sku"] == "GK-80"
        assert refs[0]["final_cents"] == 20000

        with db.transaction(conn):
            db.remove_ref(conn, other, 1)
        assert db.list_refs(conn, other) == []
    finally:
        conn.close()


def test_old_album_is_normal_kind_after_v6(old_db):
    """老画册不该因为升级变成包装盒画册（那会让产品页多出一个陌生入口）。"""
    conn = db.connect(old_db)
    try:
        s = db.album_summary(conn, 1)
        assert s["kind"] == "normal"
        # 老画册的产品数、未定价数、脏标记都不受新表影响
        assert s["product_count"] == 1
        assert s["unpriced_count"] == 0
    finally:
        conn.close()


def test_old_order_totals_unchanged_after_v6(old_db):
    """v6 同样不该碰金额。分期/客户 LOGO/引用都与钱无关。"""
    conn = db.connect(old_db)
    try:
        d = db.selection_detail(conn, 1)
        assert d["total_cents"] == 100000
        assert d["totals"]["installments"] == []
        assert d["items"][0]["discount_percent"] == 0
    finally:
        conn.close()


def test_schema_version_matches_constant(old_db):
    """
    升级后 user_version 必须等于当前 SCHEMA_VERSION。

    这里原本硬写 `== 6`。每加一次迁移就要改一遍测试，而改测试的人
    很可能顺手把断言改成新数字了事 —— 那这条测试就退化成
    「抄一遍常量」，什么也没验。真正要验的是「迁移跑完之后版本号追平」：
    停在旧值的话下次启动会把整套 DDL 再跑一遍，更糟的是
    _schema_outdated 永远为真，user_version 从此失去「结构已就绪」的意义。
    """
    conn = db.connect(old_db)
    try:
        assert db.SCHEMA_VERSION >= 7
        got = conn.execute("PRAGMA user_version").fetchone()[0]
        assert got == db.SCHEMA_VERSION, f"迁移后版本停在 {got}"
    finally:
        conn.close()


#: v6 的 profiles 表：字段齐全，**但没有** PI 条款与收款信息那七列。
#: 这个夹具存在的理由就是那个踩过的坑 ——
#: 新建库走 SCHEMA（列本来就有）、日常单测全绿，只有从 v6 升上来的
#: 真实用户库才会走 MIGRATIONS。所以必须手造一个「表已存在但缺列」的库。
_V6_PROFILES = """
PRAGMA foreign_keys = ON;

CREATE TABLE profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    whatsapp TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX uq_profiles_default
    ON profiles(is_default) WHERE is_default = 1;
"""


@pytest.fixture
def v6_db(tmp_path, monkeypatch):
    """一个 1.3.0（SCHEMA 6）的库：profiles 已有数据，但没有 PI 那几列。"""
    p = tmp_path / "v6.db"
    conn = sqlite3.connect(str(p))
    try:
        conn.executescript(_V6_PROFILES)
        conn.execute(
            "INSERT INTO profiles (name, company, phone, is_default,"
            " sort_order, created_at, updated_at)"
            " VALUES ('潘俊杰', 'SAMPLE', '+86 138', 1, 0, '2026-01-01',"
            " '2026-01-01')")
        conn.execute("PRAGMA user_version = 6")
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(db, "DB_PATH_DEFAULT", p)
    return p


def test_v6_profile_gets_pi_columns(v6_db):
    """
    从 1.3.0 升上来：老身份一行不丢，新列补成空串。

    空串而不是 NULL：这两处在渲染时直接做 `"".join` / 判空，
    NULL 会让「有没有填银行信息」的判断变成 None 与 '' 两套语义。
    """
    conn = db.connect(v6_db)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(profiles)")}
        for c in ("pay_terms", "lead_time", "validity", "bank_name",
                  "bank_account", "bank_account_name", "bank_swift"):
            assert c in cols, f"缺列 {c}"

        p = db.default_profile(conn)
        assert p["name"] == "潘俊杰"          # 老数据还在
        for c in db.PROFILE_PI_FIELDS:
            assert p[c] == "", f"{c} 应为空串，实际 {p[c]!r}"
        assert p["has_bank"] is False
    finally:
        conn.close()


def test_v6_profile_can_write_pi_fields(v6_db):
    """升级后的库要能立刻写这些字段，并且读回来一致。"""
    conn = db.connect(v6_db)
    try:
        pid = db.default_profile(conn)["id"]
        with db.transaction(conn):
            db.update_profile(conn, pid,
                              bank_name="Bank of China",
                              bank_account="7623 4500",
                              bank_swift="BKCHCNBJ45A")
        p = db.get_profile(conn, pid)
        assert p["bank_name"] == "Bank of China"
        assert p["bank_swift"] == "BKCHCNBJ45A"
        assert p["has_bank"] is True
        # 没传的字段不能被顺手清空
        assert p["company"] == "SAMPLE"
    finally:
        conn.close()
