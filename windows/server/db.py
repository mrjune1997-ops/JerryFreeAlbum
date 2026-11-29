"""
本地数据层 —— SQLite + 事务化迁移。

为什么单独一层
--------------
改币种是整套流程里唯一「一次操作改动几百条金额」的动作。放在前端做，
刷新即丢、失败无回滚、也无法追溯是谁在什么时候改的。所以它有独立的
事务边界和审计日志。

关键约定
--------
* 金额一律「分」整数（INTEGER），与 price_engine 一致。
* 改币种在单个事务里完成：产品价格、画册币种、审计记录三者同生同死。
  中途任何一步失败（缺汇率、写盘失败）整体 ROLLBACK，绝不留下
  「币种改了但价格没改」的半截状态。
* 缺汇率时 convert 模式拒绝执行，而不是跳过缺价产品——跳过会导致
  一部分换算、一部分保留，是最坏的结果。
* 每次改币种写一条 currency_changes 审计记录，保留旧币种、新币种、
  迁移方式、影响产品数、时间。金额操作必须可追溯。
"""

from __future__ import annotations

import json
import hashlib
import shutil
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
from pathlib import Path
from typing import Optional, Iterator, Iterable

from . import pricing as _pricing
from . import selection_money as _money
from . import param_values as _param_values
from .paths import data_root as _data_root

# 数据落点由 server/paths.py 统一决定：
# 开发态是 server/data，冻结成 EXE 后是 exe 同级 data（或配置指定的目录）。
DB_PATH_DEFAULT = _data_root() / "album.db"

# 表结构版本，写在库文件的 PRAGMA user_version 里。
#
# 为什么不在进程内用一个「已初始化」布尔量
# --------------------------------------
# 布尔量只能保证「本进程只跑一次 SCHEMA」，但库文件可能在中途被删掉重建
# （用户清理数据目录、从备份还原），此时进程内的标记会说谎，第一次查询就
# no such table。user_version 存在库文件内部：新文件的值是 0，自然会重新建表。
#
# 每次 connect() 只多做一条 PRAGMA 和一条 sqlite_master 计数，跳过的是
# 「整个建表脚本 + 十几次 table_info + 索引比对」。在磁盘慢的机器上
# （机械盘、被杀软扫描的数据目录）这部分是白花的，而且每次请求都要花一遍。
# 2 = 型号增加「名称」列 + 选购单两张表（1.2.0）
# 3 = 册级封面 / 品牌 LOGO（1.3.0）；身份多档 + 选购单金额参数（1.3.0 同批）
# 4 = 个人身份表 + 选购单引用身份 / 金额参数（1.3.0）
# 5 = 客户 LOGO + 多期付款（1.3.0）
# 6 = 包装盒画册 + 跨画册引用产品（1.3.0）
# 7 = 身份增 PI 条款与收款信息（1.3.0）
# 16 = 产品报价保留人民币锚值，避免往返换币分差（1.4.5）
# 17 = 选购单支持跨画册明细与商品绑定组
#
# 加列必须升这个数字。踩过一次：加了 custlogo_stored 却没升版本，
# 老库 user_version 仍是 4，_schema_outdated 判定「结构就绪」直接跳过
# 迁移，第一次出报价单就 no such column: custlogo_stored —— 单元测试
# 全绿（它们每次新建库，走的是 SCHEMA 而非 MIGRATIONS），
# 只有升级上来的真实库才会炸。
SCHEMA_VERSION = 19

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS albums (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    base_currency   TEXT    NOT NULL,          -- 录入币种，整册统一
    rule_percent    REAL    NOT NULL DEFAULT 0,
    -- 版本号：任何写操作 +1，用来判断「打包后又改过没有」
    revision        INTEGER NOT NULL DEFAULT 0,
    -- 上次打包时的版本号。revision > packed_revision 即存在未打包变更
    packed_revision INTEGER NOT NULL DEFAULT -1,
    packed_at       TEXT,
    created_at      TEXT    NOT NULL,
    updated_at      TEXT    NOT NULL,
    folder_path     TEXT    NOT NULL DEFAULT '',
    -- 册级封面与品牌 LOGO。落盘名（含扩展名）而非 id 或路径：
    -- 换一张图就是换一个 sha1 前缀，天然支持「同图去重、旧图可回收」，
    -- 也不必在库里拼相对路径（数据目录可被用户搬走、EXE 化后路径会变）。
    -- 空串 = 没设，界面显示「未上传」并给出格式要求，不是错误状态。
    -- 两者都**不递增 revision**：它们不进分享包，不该把「已打包」弄脏。
    cover_stored    TEXT    NOT NULL DEFAULT '',
    cover_filename  TEXT    NOT NULL DEFAULT '',
    logo_stored     TEXT    NOT NULL DEFAULT '',
    logo_filename   TEXT    NOT NULL DEFAULT '',
    -- 客户 LOGO：主 logo 在左、客户 logo 在右，并列在单据表头左侧。
    -- 它不是「这本画册的品牌」，而是「这次发给谁」，所以默认空、
    -- 且同样不递增 revision。
    custlogo_stored   TEXT  NOT NULL DEFAULT '',
    custlogo_filename TEXT  NOT NULL DEFAULT '',
    -- 画册类型（1.3.0）：normal | packaging。
    --
    -- 「包装盒画册」不是普通画册上的一个开关，而是另一类东西：
    -- 它的产品通常是盒子/外箱，且需要把**其他画册**里的灯具引进来，
    -- 才能对客户说清「这款灯装这个盒」。所以类型必须在册上，
    -- 决定了产品页要不要出现「从其他画册调用产品」这个入口。
    --
    -- 需求原文把它标为「可选板块，非出表必要」，因此：
    --   * 它不改变打包产物（引用产品不进分享包，见 album_refs 的注释）；
    --   * 老库补列时默认 'normal'，行为与 1.2.x 完全一致。
    kind              TEXT  NOT NULL DEFAULT 'normal'
    ,show_price       INTEGER NOT NULL DEFAULT 1
);

-- Reusable model labels shown as quick-add chips in the product editor.
-- A label is a suggestion; selecting it creates an ordinary product variant,
-- with that product's own independent price and details.
CREATE TABLE IF NOT EXISTS model_tag (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id    INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    code        TEXT NOT NULL COLLATE NOCASE,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    UNIQUE(album_id, code)
);
CREATE INDEX IF NOT EXISTS idx_model_tag_album ON model_tag(album_id, sort_order, code);

CREATE TABLE IF NOT EXISTS products (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id             INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    sku                  TEXT    NOT NULL,
    name                 TEXT    NOT NULL DEFAULT '',
    -- 品类：「LED投光灯FL-200」里的「LED投光灯」。
    -- 导入时从文件夹名拆出来，用来做画册分组、按品类套规则、客户按品类筛。
    -- 允许为空：只有型号没有品类的产品线很常见，留空比瞎猜一个分类好。
    category             TEXT    NOT NULL DEFAULT '',
    -- 录入价：真价，单位为「分」，币种 = albums.base_currency
    -- NULL 表示未定价（打包必须拦下）
    price_base_cents     INTEGER,
    -- 单品覆盖价，同样以录入币种计
    price_override_cents INTEGER,
    price_visible        INTEGER NOT NULL DEFAULT 1,
    sort_order           INTEGER NOT NULL DEFAULT 0,
    -- 脏标记：改动后置 1，打包后清零。未打包变更数 = SUM(dirty)
    dirty                INTEGER NOT NULL DEFAULT 1,
    -- 产品规格参数（Volt/Chip/Lumen…），JSON 对象字符串。
    -- 画册的核心卖点在参数表；没有它产品只剩型号+价格。
    -- 允许为空对象：不是每个产品都有完整参数（如只有电压的灯板）。
    spec_json            TEXT    NOT NULL DEFAULT '{}',
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_products_album ON products(album_id);

-- 产品下的型号。一个产品可以挂多个型号（汽车大灯 Y220 → H1/H4/H11/H7/9005），
-- 每个型号各自报价。
--
-- 为什么单独一张表而不是塞进 spec_json
-- ----------------------------------
-- 型号要能被单独改价、单独置脏、单独校验未定价，还要在打包时逐个列出。
-- 塞进 JSON 之后这些都得在 Python 里遍历字符串，既没法建索引，
-- 也没法让「改一个型号的价」只脏一行。
--
-- 与 products.price_base_cents 的关系
-- ----------------------------------
-- 无型号的产品仍用产品级价格（老数据、以及「就一个价」的简单产品）。
-- 一旦有了型号，价格以型号为准，产品级价格不再参与计算 ——
-- 两套价并存一定会打架：改型号价产品价不动，用户看到两个不一样的数字。
CREATE TABLE IF NOT EXISTS product_variants (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id           INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    code                 TEXT    NOT NULL,          -- 型号：H1 / H4 / 9005
    -- 型号的显示名称，如「LED 远光 H4 · 6000K」。
    -- 允许为空：绝大多数型号 code 本身就能当名字用，留空时前端回落成 code。
    -- 单独一列而不是拼进 code，是因为 code 参与唯一约束、会出现在型号比对里，
    -- 塞进一段人话描述会让「同型号不同描述」变成两条互不相认的记录。
    name                 TEXT    NOT NULL DEFAULT '',
    price_base_cents     INTEGER,                   -- 同产品：单位分，币种=画册币种
    price_override_cents INTEGER,
    price_visible        INTEGER NOT NULL DEFAULT 1,
    sort_order           INTEGER NOT NULL DEFAULT 0,
    dirty                INTEGER NOT NULL DEFAULT 1,
    -- 型号自己的参数。同一系列不同型号常差在功率/流明/接口，
    -- 共用产品级参数表会让客户拿着 H1 的参数去比对 H4。
    --
    -- NULL  = 跟随产品级（绝大多数型号属于这种：参数完全一致，只是接口不同）
    -- '{}'  = 这个型号显式没有参数（产品级有参数，但这一款确实没有）
    -- 用可空列而不是 DEFAULT '{}'，就是为了让这两种意图分得开。
    -- 显示时按覆盖语义合并：产品级打底，型号自己的同名键盖掉。
    spec_json            TEXT,
    spec_mode            TEXT NOT NULL DEFAULT 'inherit',
    created_at           TEXT    NOT NULL,
    updated_at           TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_variants_product ON product_variants(product_id);
-- 同一产品下型号不许重名，但不同产品可以有同名型号（各家的 H4 互不相干）
CREATE UNIQUE INDEX IF NOT EXISTS uq_variants_code
    ON product_variants(product_id, code);

CREATE TABLE IF NOT EXISTS param_tag (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    aliases TEXT NOT NULL DEFAULT '[]',
    data_type TEXT NOT NULL DEFAULT 'number',
    unit TEXT NOT NULL DEFAULT '',
    step REAL NOT NULL DEFAULT 1,
    group_id TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    use_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    merged_to TEXT
);

CREATE TABLE IF NOT EXISTS product_param (
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES param_tag(id),
    value_text TEXT NOT NULL,
    value_num REAL,
    value_min REAL,
    value_max REAL,
    unit TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (product_id, tag_id)
);
CREATE INDEX IF NOT EXISTS idx_pp_tag_num ON product_param(tag_id, value_num);
CREATE INDEX IF NOT EXISTS idx_pp_tag_range ON product_param(tag_id, value_min, value_max);

CREATE TABLE IF NOT EXISTS variant_param (
    variant_id INTEGER NOT NULL REFERENCES product_variants(id) ON DELETE CASCADE,
    tag_id TEXT NOT NULL REFERENCES param_tag(id),
    value_text TEXT NOT NULL,
    value_num REAL,
    value_min REAL,
    value_max REAL,
    unit TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (variant_id, tag_id)
);

-- 改币种审计：金额操作必须留痕，无法追溯的改动等于没有记录
CREATE TABLE IF NOT EXISTS currency_changes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id       INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    from_currency  TEXT    NOT NULL,
    to_currency    TEXT    NOT NULL,
    mode           TEXT    NOT NULL,           -- keep | convert | clear
    affected       INTEGER NOT NULL,           -- 受影响产品数
    cleared        INTEGER NOT NULL,           -- 其中被清空的数量
    rate_field     TEXT,                       -- convert 时用的牌价字段
    rate_value     REAL,                       -- convert 时用的牌价数值
    note           TEXT    NOT NULL DEFAULT '',
    created_at     TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_curchg_album ON currency_changes(album_id);

-- Canonical CNY value for each editable catalogue price. Values in products /
-- product_variants remain in albums.base_currency for API compatibility; this
-- table prevents exchange-rate rounding from accumulating across switches.
CREATE TABLE IF NOT EXISTS price_anchors (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id    INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    owner_kind  TEXT NOT NULL CHECK(owner_kind IN ('product','variant')),
    owner_id    INTEGER NOT NULL,
    field       TEXT NOT NULL CHECK(field IN ('price_base_cents','price_override_cents','lump_price_cents','lump_min_cents','lump_max_cents') OR (owner_kind='variant' AND field GLOB 'tier_[0-9]*')),
    cny_cents   INTEGER NOT NULL CHECK(cny_cents >= 0),
    UNIQUE(owner_kind, owner_id, field)
);
CREATE INDEX IF NOT EXISTS idx_price_anchors_album ON price_anchors(album_id);
CREATE TRIGGER IF NOT EXISTS cleanup_product_price_anchors
AFTER DELETE ON products BEGIN
    DELETE FROM price_anchors WHERE owner_kind='product' AND owner_id=OLD.id;
    DELETE FROM price_anchors WHERE owner_kind='variant'
      AND owner_id IN (SELECT id FROM product_variants WHERE product_id=OLD.id);
END;
CREATE TRIGGER IF NOT EXISTS cleanup_variant_price_anchors
AFTER DELETE ON product_variants BEGIN
    DELETE FROM price_anchors WHERE owner_kind='variant' AND owner_id=OLD.id;
END;

-- 打包记录。每次打包留一条，含当时的产品数、版本号、包大小。
CREATE TABLE IF NOT EXISTS pack_records (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id      INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    revision      INTEGER NOT NULL,
    product_count INTEGER NOT NULL,
    blocked       INTEGER NOT NULL DEFAULT 0,  -- 1 = 因阻塞项未真正生成
    blockers      TEXT    NOT NULL DEFAULT '', -- JSON 字符串，便于回看当时卡在哪
    size_bytes    INTEGER,
    pack_path     TEXT    NOT NULL DEFAULT '', -- 实际产物路径，下载时按它取文件
    created_at    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pack_album ON pack_records(album_id);

-- 产品图片。图片本身存在磁盘上（data/images/<album_id>/），库里只记元信息。
--
-- product_id 允许为 NULL，含义是「待认领」：导入时文件名里没认出型号的图，
-- 先原样收下、留着原文件名，让用户在界面上点一下指给某个产品。
-- 直接丢弃是最差的做法 —— 用户得回到文件夹重新挑一遍。
--
-- stored 是内容 sha1 的前 20 位，同一张图重复导入不会存两份
-- （画册素材里「同一张图放进两个文件夹」非常常见）。
CREATE TABLE IF NOT EXISTS images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id    INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    product_id  INTEGER REFERENCES products(id) ON DELETE CASCADE,
    -- 型号级图片。NULL = 产品级（整条产品线共用，比如系列全家福）。
    -- 有值时这张图只在该型号下出现，产品卡片用第一张产品级图当封面。
    variant_id  INTEGER REFERENCES product_variants(id) ON DELETE CASCADE,
    filename    TEXT    NOT NULL,              -- 原始文件名，认领时给人看
    stored      TEXT    NOT NULL,              -- 落盘名（sha1 前缀）
    ext         TEXT    NOT NULL DEFAULT '.jpg',
    width       INTEGER NOT NULL DEFAULT 0,
    height      INTEGER NOT NULL DEFAULT 0,
    bytes       INTEGER NOT NULL DEFAULT 0,    -- 原图字节数，用于展示节省了多少
    guess       TEXT    NOT NULL DEFAULT '',   -- 导入时猜到的型号，认领时给建议
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_images_album ON images(album_id);
CREATE INDEX IF NOT EXISTS idx_images_product ON images(product_id);
-- 去重的粒度是「同一产品/型号 + 同一张图」，不是「同一画册 + 同一张图」：
-- 一张系列全家福可能要给几个产品各挂一次，物理文件仍只有一份（按 sha1 存）。
-- product_id / variant_id 为 NULL 时不能用普通唯一索引 —— SQLite 里 NULL 互不相等，
-- 待认领区会堆出无数条同一张图。所以用 COALESCE 折成 0 再比。
--
-- 这个索引依赖 variant_id，老库里没有这一列，所以不能写死在这里，
-- 统一由 _post_migration_indexes 在补列之后建（并负责重建旧版索引）。

-- 选购单：从一本画册里挑产品/型号、填数量，汇总成一份可发给客户的报价。
--
-- 为什么不复用 pack_records
-- ------------------------
-- 分享包是「整本画册的出口」，一次打包就把全册定死；选购单是「这一次询价的
-- 结果」，同一本画册会同时存在十几份针对不同客户的清单。两者的生命周期、
-- 数量级、能否并发存在都不一样，硬塞进一张表只会互相拖累。
--
-- 价格存快照（selection_items.unit_price_cents）而不是每次按当前价重算：
-- 客户手里拿着上周的清单回来对账时，必须能重现当时的数字。当前价另外查出来
-- 做对比（前端显示「价格已变」），改不改由人决定，不静默改单。
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    contact TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'zh-Hans',
    trade_terms TEXT NOT NULL DEFAULT '',
    payment_terms TEXT NOT NULL DEFAULT '',
    bank_info TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_customers_updated ON customers(status, updated_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS selection_orders (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id   INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    title      TEXT    NOT NULL DEFAULT '',
    customer   TEXT    NOT NULL DEFAULT '',   -- 客户名称，可留空
    note       TEXT    NOT NULL DEFAULT '',   -- 交期 / 付款方式等备注
    currency   TEXT    NOT NULL DEFAULT '',   -- 建单时的录入币种；空 = 跟随画册
    -- 这张单以谁的名义出。NULL = 用当时的默认身份。
    -- 存 id 而不是把姓名职位拷进来：同一个人换手机号时，
    -- 已经发出去的单子下次重新生成应当用新号码，而不是永远的旧快照。
    -- 姓名职位这类信息不是金额，不需要「发出时的快照」语义。
    profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    -- 整单金额参数（1.3.0）。全部为「分」整数或百分比，0 = 不使用该参数。
    --
    -- 为什么这些参数在**单**上而不是在册上
    -- ----------------------------------
    -- 同一本画册对不同客户有不同条件：A 客户要含税、B 客户走 FOB 不含运费、
    -- C 客户分期付定金。放在册上就只能整册一刀切，逼用户为每个客户各建一本册。
    --
    -- discount_cents 是「整单减免」的**金额**而非百分比：业务里谈的是
    -- 「这单给你抹掉 500」远远多于「给你打 2.5 折」，百分比还得用户自己算。
    discount_cents   INTEGER NOT NULL DEFAULT 0,
    freight_cents    INTEGER NOT NULL DEFAULT 0,   -- 运费
    tax_percent      REAL    NOT NULL DEFAULT 0,   -- 税率（%）
    tax_included     INTEGER NOT NULL DEFAULT 0,   -- 单价已含税：合计不再加一遍
    deposit_percent  REAL    NOT NULL DEFAULT 0,   -- 定金比例（%），0 = 不分期
    -- 多期付款（1.3.0）：JSON 数组，如 [{"label":"定金","percent":30}, ...]。
    --
    -- 为什么存 JSON 而不是另开一张 selection_installments 表
    -- ------------------------------------------------
    -- 分期只有「期数、名字、比例」三个字段，永远整组读、整组写，
    -- 从不单独查询某一期，也不会跨单聚合。开表要付三份代价：
    -- 迁移多一张表、删单多一层级联、读单多一次 JOIN —— 换不来任何查询能力。
    -- 期数上限 6（selection_money.MAX_INSTALLMENTS），一行的 JSON 也就两百来字节。
    --
    -- 空数组 = 不分期，与旧版的 deposit_percent 单期行为互不影响。
    installments_json TEXT   NOT NULL DEFAULT '[]',
    clauses_json TEXT NOT NULL DEFAULT '[]',
    stamp_data TEXT NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_selection_album ON selection_orders(album_id);

-- 选购单明细。product_id 必填（清单里没有「无主」的一行），
-- variant_id 可空：没有型号的产品直接按产品级价格卖。
CREATE TABLE IF NOT EXISTS selection_items (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id         INTEGER NOT NULL REFERENCES selection_orders(id) ON DELETE CASCADE,
    product_id       INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    variant_id       INTEGER REFERENCES product_variants(id) ON DELETE CASCADE,
    qty              INTEGER NOT NULL DEFAULT 1,   -- 套数 / 个数
    unit             TEXT    NOT NULL DEFAULT '套', -- 套 / 个 / 件 / 箱
    unit_price_cents INTEGER NOT NULL DEFAULT 0,   -- 加入时的对外价快照（分）
    -- 行折扣（%）。临时给某个客户让价而不改库里的对外价 ——
    -- 改库里的价会让下一个客户也拿到这个折扣，且污染画册。
    -- 报价单上的「单价」显示的是折后价，小计 = 折后单价 × 数量，
    -- 取整顺序见 selection_money 的说明（先折单价再乘数量）。
    discount_percent REAL    NOT NULL DEFAULT 0,
    unit_reduction_cents INTEGER NOT NULL DEFAULT 0,
    source_reduction_cents INTEGER,
    source_reduction_currency TEXT NOT NULL DEFAULT '',
    tier_snapshot_json TEXT NOT NULL DEFAULT '[]',
    binding_group_id INTEGER,                -- 同一选购单内绑定成组；NULL = 独立商品
    sort_order       INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_selection_items_order ON selection_items(order_id);
-- 同一单里同一「产品 + 型号」只留一行：重复点「加入」应该是数量 +1，
-- 而不是在清单里堆出两行一样的货。variant_id 为 NULL 时 SQLite 认为互不相等，
-- 所以唯一索引不在这里建，由 add_selection_item 在事务里做合并。
CREATE INDEX IF NOT EXISTS idx_selection_items_prod
    ON selection_items(order_id, product_id, COALESCE(variant_id, 0));

-- 跨画册产品引用（1.3.0）：包装盒画册把别的画册里的灯具「借」过来摆在一起。
--
-- 为什么是引用而不是复制
-- ----------------------
-- 复制一份到包装盒画册，价格就分叉了：灯具那边改了价，盒子画册里还是旧价，
-- 而客户只看到一张纸上的两个数字。引用则永远指向唯一的产品行。
--
-- 为什么不用 products.album_id 加个「也属于」标记
-- --------------------------------------------
-- 一个产品可以被多个包装盒画册引用，而 products.album_id 是单值。
-- 硬塞会变成「最后一次引用抢走归属」，原画册的产品列表里就少了一行。
--
-- 为什么这些引用不进打包产物、不递增 revision
-- ----------------------------------------
-- 需求写明「仅增加板块为可选，非出表必要」。包装盒画册的分享包本来
-- 就不含被引用产品的图与价（那是另一本册的责任），所以引用增删
-- 不改变打包内容 —— 与封面/LOGO 同一条理由。
CREATE TABLE IF NOT EXISTS album_refs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id    INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    -- 被引用的产品。ON DELETE CASCADE：源产品删了，这条引用自动消失，
    -- 界面不会留下一个点不开的空行。
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_album_refs
    ON album_refs(album_id, product_id);
CREATE INDEX IF NOT EXISTS idx_album_refs_album ON album_refs(album_id);

-- 手机端配对设备。令牌存这里而非内存：PC 重启后手机仍能用，
-- 用户不必每次开机都重新扫码；要收回权限就在设备列表里点撤销。
CREATE TABLE IF NOT EXISTS mobile_devices (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id  TEXT    NOT NULL UNIQUE,
    token      TEXT    NOT NULL UNIQUE,       -- dt_ 前缀，Bearer 认证用
    name       TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL,
    last_seen  TEXT    NOT NULL,
    remark     TEXT    NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_mobdev_token ON mobile_devices(token);

-- 应用级设置。键值结构而不是定列：这些参数会随版本增减，
-- 每加一个都写 ALTER TABLE 不现实，而且老库补列的默认值也难统一。
-- 合法键与取值范围由 server/settings.py 的白名单把关，不在这里约束。
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL                  -- JSON 标量，读回时按白名单还原类型
);

-- 个人身份 / 名片。单据表头上「谁在卖」的那一组信息。
--
-- 为什么是独立一张表而不是 app_settings 的几个键
-- --------------------------------------------
-- app_settings 的白名单只认 int/bool 标量（像素、开关），
-- 名字、职位、电话是自由文本，塞进去要先扩类型系统，还得为「多档」再造
-- 一套 key 命名前缀，等于把一张表硬拆成 N 行。身份天然是多条记录。
--
-- 为什么是应用级而不是册级
-- ------------------------
-- 同一个人会拿不同画册谈不同客户，但名片是同一张；按册存会让用户在
-- 每本画册里重复填一遍。需要「这本册用另一个人」时，由单据引用某个身份
-- （selection_orders.profile_id），而不是复制一份数据。
--
-- is_default：新单据不指定身份时用哪一张。允许多张表存在、只有一张为默认，
-- 由 SQL 层保证（写入时先清零其它张），不靠应用层自觉。
--
-- 这些字段直接进客户看到的报价单，所以**不参与打包版本号**：
-- 改一个电话号码不该让用户重打 90MB 的包（同封面 / LOGO 的理由）。
CREATE TABLE IF NOT EXISTS profiles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL DEFAULT '',   -- 姓名
    title       TEXT    NOT NULL DEFAULT '',   -- 职位
    company     TEXT    NOT NULL DEFAULT '',   -- 公司
    phone       TEXT    NOT NULL DEFAULT '',   -- 联系电话
    whatsapp    TEXT    NOT NULL DEFAULT '',   -- WhatsApp
    email       TEXT    NOT NULL DEFAULT '',   -- 邮箱（客户常要一个书面往返地址）
    is_default  INTEGER NOT NULL DEFAULT 0,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    -- PI 条款与收款信息（1.3.0）。
    --
    -- 为什么挂在身份上而不是新建一张「公司资料」表
    -- ------------------------------------------------
    -- 这些字段回答的是「这张 PI 由谁开、钱打给谁」，和名片是同一件事：
    -- 换一套收款账户，往往就意味着换一家公司主体或换一个人出面。
    -- 挂到身份上，用户给不同客户开不同抬头时各选各的身份，条款跟着走 ——
    -- 不用在每张单上手抄一遍账户信息。
    --
    -- 为什么不进 app_settings
    -- ----------------------
    -- app_settings 只认 int/bool 标量（像素、开关），这里是自由文本。
    -- 自由文本 + 多条记录 = 名片，已经是 profiles 的形状。
    --
    -- 留空 = PI 上不印这一栏。不是所有单子都要银行信息：
    -- 客户自提、货到付款的场合印一栏空账户只会让对方困惑。
    pay_terms         TEXT NOT NULL DEFAULT '',  -- 付款方式，如「30% 定金，余款发货前付清」
    lead_time         TEXT NOT NULL DEFAULT '',  -- 交期，如「15 天」
    validity          TEXT NOT NULL DEFAULT '',  -- 报价有效期，如「30 天」
    bank_name         TEXT NOT NULL DEFAULT '',  -- 收款银行
    bank_account      TEXT NOT NULL DEFAULT '',  -- 收款账号
    bank_account_name TEXT NOT NULL DEFAULT '',  -- 账户名
    bank_swift        TEXT NOT NULL DEFAULT '',  -- SWIFT / BIC（跨境收款要）
    stamp_data        TEXT NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

-- 同一时刻最多一张默认身份。用部分索引在库层强制：
-- 应用层「先把别人清零」的写法一旦漏了某条路径，就会同时出现两张默认，
-- 而那时的表现是「新单据随机挂到某个人名下」，极难查。
CREATE UNIQUE INDEX IF NOT EXISTS uq_profiles_default
    ON profiles(is_default) WHERE is_default = 1;
"""

# 老库升级：SCHEMA 里新加的列，SQLite 不会自动补，需要显式 ALTER。
# 每项是 (表, 列, 列定义)。已存在则跳过，可反复执行。
MIGRATIONS = (
    ("albums", "show_price", "INTEGER NOT NULL DEFAULT 1"),
    ("product_variants", "price_tiers_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("selection_orders", "clauses_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("selection_orders", "stamp_data", "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "stamp_data", "TEXT NOT NULL DEFAULT ''"),
    ("selection_items", "unit_reduction_cents", "INTEGER NOT NULL DEFAULT 0"),
    ("selection_items", "source_reduction_cents", "INTEGER"),
    ("selection_items", "source_reduction_currency", "TEXT NOT NULL DEFAULT ''"),
    ("selection_items", "tier_snapshot_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("mobile_devices", "remark", "TEXT NOT NULL DEFAULT ''"),
    ("selection_orders", "customer_id", "INTEGER REFERENCES customers(id) ON DELETE SET NULL"),
    ("selection_orders", "source_order_no", "TEXT NOT NULL DEFAULT ''"),
    ("selection_orders", "order_no", "TEXT NOT NULL DEFAULT ''"),
    ("selection_orders", "order_date", "TEXT NOT NULL DEFAULT ''"),
    ("selection_orders", "language", "TEXT NOT NULL DEFAULT 'zh-Hans'"),
    ("selection_orders", "customer_info_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("selection_orders", "fx_snapshot_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("selection_orders", "source_discount_currency", "TEXT NOT NULL DEFAULT ''"),
    ("selection_orders", "source_discount_cents", "INTEGER"),
    ("selection_orders", "source_freight_currency", "TEXT NOT NULL DEFAULT ''"),
    ("selection_orders", "source_freight_cents", "INTEGER"),
    ("selection_items", "source_currency", "TEXT NOT NULL DEFAULT ''"),
    ("selection_items", "source_unit_cents", "INTEGER"),
    ("profiles", "address", "TEXT NOT NULL DEFAULT ''"),
    ("albums",   "revision",        "INTEGER NOT NULL DEFAULT 0"),
    ("albums",   "packed_revision", "INTEGER NOT NULL DEFAULT -1"),
    ("albums",   "packed_at",       "TEXT"),
    ("albums",   "folder_path",      "TEXT NOT NULL DEFAULT ''"),
    ("products", "dirty",           "INTEGER NOT NULL DEFAULT 1"),
    ("products", "category",        "TEXT NOT NULL DEFAULT ''"),
    ("products", "spec_json",       "TEXT NOT NULL DEFAULT '{}'"),
    ("products", "pricing_mode",   "TEXT NOT NULL DEFAULT 'per_variant'"),
    ("products", "lump_type",      "TEXT"),
    ("products", "lump_price_cents", "INTEGER"),
    ("products", "lump_min_cents", "INTEGER"),
    ("products", "lump_max_cents", "INTEGER"),
    ("products", "lump_note",      "TEXT NOT NULL DEFAULT ''"),
    # 不加 DEFAULT：老库补列时全部为 NULL = 跟随产品级，正是想要的默认行为。
    ("product_variants", "spec_json", "TEXT"),
    ("product_variants", "dirty", "INTEGER NOT NULL DEFAULT 1"),
    ("product_variants", "spec_mode", "TEXT NOT NULL DEFAULT 'inherit'"),
    ("product_variants", "barcode", "TEXT NOT NULL DEFAULT ''"),
    ("product_variants", "min_qty", "INTEGER"),
    ("variant_param", "sort_order", "INTEGER NOT NULL DEFAULT 0"),
    ("selection_items", "pricing_mode", "TEXT NOT NULL DEFAULT 'per_variant'"),
    ("product_variants", "name",      "TEXT NOT NULL DEFAULT ''"),
    ("images",   "variant_id",      "INTEGER REFERENCES product_variants(id) ON DELETE CASCADE"),
    ("pack_records", "pack_path",   "TEXT NOT NULL DEFAULT ''"),
    # 册级封面 / 品牌 LOGO（1.3.0）。老库补列后为空串 = 未上传，行为与旧版一致。
    ("albums",   "cover_stored",     "TEXT NOT NULL DEFAULT ''"),
    ("albums",   "cover_filename",   "TEXT NOT NULL DEFAULT ''"),
    # 单据身份（1.3.0）。NULL = 跟随默认身份，老单子行为不变。
    ("selection_orders", "profile_id",
     "INTEGER REFERENCES profiles(id) ON DELETE SET NULL"),
    # 单据金额参数（1.3.0）。老库补 0 = 不使用，与旧版算出的金额完全一致。
    ("selection_orders", "discount_cents",  "INTEGER NOT NULL DEFAULT 0"),
    ("selection_orders", "freight_cents",   "INTEGER NOT NULL DEFAULT 0"),
    ("selection_orders", "tax_percent",     "REAL NOT NULL DEFAULT 0"),
    ("selection_orders", "tax_included",    "INTEGER NOT NULL DEFAULT 0"),
    ("selection_orders", "deposit_percent", "REAL NOT NULL DEFAULT 0"),
    # 行折扣（1.3.0）。0 = 不打折，旧数据的金额不变。
    ("selection_items",  "discount_percent", "REAL NOT NULL DEFAULT 0"),
    ("selection_items",  "binding_group_id", "INTEGER"),
    ("albums",   "logo_stored",      "TEXT NOT NULL DEFAULT ''"),
    ("albums",   "logo_filename",    "TEXT NOT NULL DEFAULT ''"),
    # 多期付款（1.3.0）。老库补 '[]' = 不分期，金额与旧版完全一致。
    ("selection_orders", "installments_json", "TEXT NOT NULL DEFAULT '[]'"),
    # 客户 LOGO（1.3.0）。与品牌 LOGO 并列在单据表头：主 logo 在左、客户在右。
    ("albums",   "custlogo_stored",   "TEXT NOT NULL DEFAULT ''"),
    ("albums",   "custlogo_filename", "TEXT NOT NULL DEFAULT ''"),
    # 画册类型（1.3.0）。老库补 'normal' = 行为与 1.2.x 完全一致。
    # album_refs 是新表，由 SCHEMA 的 CREATE TABLE IF NOT EXISTS 建，
    # 不需要在 MIGRATIONS 里出现（那里只处理「表已存在但缺列」）。
    ("albums",   "kind",              "TEXT NOT NULL DEFAULT 'normal'"),
    # PI 条款与收款信息（1.3.0）。老库补空串 = PI 上不印这两栏，
    # 行为与 1.3.0 完全一致。
    ("profiles", "pay_terms",         "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "lead_time",         "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "validity",          "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "bank_name",         "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "bank_account",      "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "bank_account_name", "TEXT NOT NULL DEFAULT ''"),
    ("profiles", "bank_swift",        "TEXT NOT NULL DEFAULT ''"),
)


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """给已存在的老库补列。新库由 SCHEMA 直接建好，这里什么也不做。"""
    for table, column, ddl in MIGRATIONS:
        try:
            existing = _column_names(conn, table)
        except sqlite3.Error:
            continue
        if not existing:
            continue          # 表还不存在，SCHEMA 会建
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _migrate_tier_anchors(conn: sqlite3.Connection) -> None:
    definition = conn.execute("SELECT sql FROM sqlite_master WHERE name='price_anchors'").fetchone()
    if not definition or "tier_" in definition[0]:
        return
    # Rebuild the old CHECK constraint inside the same migration transaction.
    for name in ("cleanup_product_price_anchors", "cleanup_variant_price_anchors"):
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    start = SCHEMA.index("CREATE TABLE IF NOT EXISTS price_anchors (")
    end = SCHEMA.index(";", start)
    conn.execute(SCHEMA[start:end].replace("price_anchors (", "price_anchors_new (", 1))
    conn.execute("INSERT INTO price_anchors_new SELECT * FROM price_anchors")
    conn.execute("DROP TABLE price_anchors")
    conn.execute("ALTER TABLE price_anchors_new RENAME TO price_anchors")
    conn.execute("CREATE INDEX idx_price_anchors_album ON price_anchors(album_id)")
    for name in ("cleanup_product_price_anchors", "cleanup_variant_price_anchors"):
        start = SCHEMA.index("CREATE TRIGGER IF NOT EXISTS " + name)
        end = SCHEMA.index("END;", start) + 4
        conn.execute(SCHEMA[start:end])


_PRICE_ANCHOR_FIELDS = {
    "product": ("price_base_cents", "price_override_cents", "lump_price_cents",
                "lump_min_cents", "lump_max_cents"),
    "variant": ("price_base_cents", "price_override_cents"),
}


def _put_price_anchor(conn: sqlite3.Connection, album_id: int, owner_kind: str,
                      owner_id: int, field: str, cents: int | None) -> None:
    if cents is None:
        conn.execute(
            "DELETE FROM price_anchors WHERE owner_kind=? AND owner_id=? AND field=?",
            (owner_kind, owner_id, field),
        )
        return
    conn.execute(
        "INSERT INTO price_anchors(album_id,owner_kind,owner_id,field,cny_cents) "
        "VALUES(?,?,?,?,?) ON CONFLICT(owner_kind,owner_id,field) "
        "DO UPDATE SET album_id=excluded.album_id,cny_cents=excluded.cny_cents",
        (album_id, owner_kind, owner_id, field, int(cents)),
    )


def set_price_anchor(conn: sqlite3.Connection, owner_kind: str, owner_id: int,
                     field: str, amount_cents: int | None, currency: str) -> None:
    """Keep a canonical CNY amount for prices edited through the normal APIs.

    Editing a foreign-currency amount invalidates its old anchor. The next
    explicit currency conversion will establish a fresh CNY value using that
    conversion's rate snapshot.
    """
    if owner_kind not in _PRICE_ANCHOR_FIELDS or field not in _PRICE_ANCHOR_FIELDS[owner_kind]:
        raise ValueError("unsupported price anchor field")
    if owner_kind == "product":
        row = conn.execute("SELECT album_id FROM products WHERE id=?", (owner_id,)).fetchone()
    else:
        row = conn.execute("SELECT p.album_id FROM product_variants v JOIN products p ON p.id=v.product_id WHERE v.id=?", (owner_id,)).fetchone()
    if row is None:
        return
    if currency.upper() == "CNY":
        _put_price_anchor(conn, int(row["album_id"]), owner_kind, owner_id, field, amount_cents)
    else:
        _put_price_anchor(conn, int(row["album_id"]), owner_kind, owner_id, field, None)


def _seed_cny_price_anchors(conn: sqlite3.Connection) -> None:
    """Backfill exact anchors for existing CNY catalogue prices on schema upgrade."""
    products = conn.execute(
        "SELECT p.id,p.album_id,a.base_currency,p.price_base_cents,p.price_override_cents,"
        "p.lump_price_cents,p.lump_min_cents,p.lump_max_cents "
        "FROM products p JOIN albums a ON a.id=p.album_id WHERE a.base_currency='CNY'"
    ).fetchall()
    for row in products:
        for field in _PRICE_ANCHOR_FIELDS["product"]:
            _put_price_anchor(conn, int(row["album_id"]), "product", int(row["id"]), field, row[field])
    variants = conn.execute(
        "SELECT v.id,p.album_id,v.price_base_cents,v.price_override_cents "
        "FROM product_variants v JOIN products p ON p.id=v.product_id "
        "JOIN albums a ON a.id=p.album_id WHERE a.base_currency='CNY'"
    ).fetchall()
    for row in variants:
        for field in _PRICE_ANCHOR_FIELDS["variant"]:
            _put_price_anchor(conn, int(row["album_id"]), "variant", int(row["id"]), field, row[field])


def _seed_model_tags(conn: sqlite3.Connection, album_ids: set[int] | None = None) -> None:
    """Seed the reusable model picker from existing product variants once."""
    where, args = "", []
    if album_ids is not None:
        ids = sorted(int(value) for value in album_ids)
        if not ids:
            return
        where = " AND p.album_id IN (" + ",".join("?" for _ in ids) + ")"
        args.extend(ids)
    conn.execute(
        "INSERT OR IGNORE INTO model_tag(album_id,code,sort_order,created_at) "
        "SELECT p.album_id, v.code, MIN(v.sort_order), MIN(v.created_at) "
        "FROM product_variants v JOIN products p ON p.id=v.product_id "
        "WHERE trim(v.code)<>''" + where + " GROUP BY p.album_id, v.code COLLATE NOCASE",
        args,
    )


def _post_migration_indexes(conn: sqlite3.Connection) -> None:
    """
    依赖新增列的索引，必须在补列之后建。
    不能写进 SCHEMA —— 老库执行 SCHEMA 时还没有 dirty 列，
    建索引会直接抛 no such column。
    """
    conn.execute("CREATE INDEX IF NOT EXISTS idx_selection_customer ON selection_orders(customer_id, order_date DESC, id DESC)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_products_dirty"
        " ON products(album_id, dirty)"
    )

    # 图片去重索引要带 variant_id。老库里是旧版三列索引，直接 CREATE IF NOT EXISTS
    # 会认为「同名索引已存在」而跳过，导致型号级图片挂载被误判重复。
    # 所以先比一下索引定义，不同就重建。
    want = "(album_id, stored, COALESCE(product_id, 0), COALESCE(variant_id, 0))"
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name='uq_images_album_stored'"
    ).fetchone()
    if row is None or "variant_id" not in (row["sql"] or ""):
        conn.execute("DROP INDEX IF EXISTS uq_images_album_stored")
        conn.execute(
            f"CREATE UNIQUE INDEX uq_images_album_stored ON images{want}"
        )

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_images_variant"
        " ON images(variant_id)"
    )


class MigrateError(Exception):
    """改币种失败。code 供前端映射文案，detail 给开发者看。"""

    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


@dataclass
class Album:
    id: int
    name: str
    base_currency: str
    rule_percent: float
    show_price: bool = True


def connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """
    建立连接。row_factory 用 Row，便于按列名取值。

    顺手确保表存在：SQLite 打开不存在的文件会静默建一个空库，
    随后第一条 SQL 就报 no such table。把 init 放在这里，
    无论服务刚启动、还是运行中库被删了重建，都不会 500。

    已经建过的库只读一次 PRAGMA user_version 就跳过整套 DDL ——
    见 SCHEMA_VERSION 处的说明。
    """
    path = Path(db_path) if db_path else DB_PATH_DEFAULT
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if _schema_outdated(conn):
        old_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        backup = None
        if old_version < SCHEMA_VERSION and path.is_file() and path.stat().st_size:
            stamp = datetime.now().astimezone().strftime("%Y%m%d%H%M%S%f")
            backup = path.with_name(f"{path.name}.bak-{stamp}")
            backup_conn = sqlite3.connect(str(backup))
            try:
                conn.backup(backup_conn)
            finally:
                backup_conn.close()
        had_model_tags = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_tag'"
        ).fetchone() is not None
        had_price_anchors = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='price_anchors'"
        ).fetchone() is not None
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            ddl = SCHEMA.replace("PRAGMA journal_mode = WAL;", "").replace("PRAGMA foreign_keys = ON;", "")
            conn.executescript("BEGIN IMMEDIATE;\n" + ddl)
            _apply_migrations(conn)         # 给老库补列，同样幂等
            _migrate_tier_anchors(conn)
            if old_version < 15 or not had_model_tags:
                _seed_model_tags(conn)
            if old_version < 16 or not had_price_anchors:
                _seed_cny_price_anchors(conn)
            _post_migration_indexes(conn)   # 依赖新列的索引
            if old_version < 8:
                _migrate_legacy_specs(conn, path.parent)
                report_path = path.with_name("migration_report.json")
                report = json.loads(report_path.read_text(encoding="utf-8"))
                report.update(from_schema=old_version, to_schema=SCHEMA_VERSION, backup=str(backup) if backup else None)
                report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            from .catalogue_search import init_fts
            init_fts(conn)
            if old_version >= 8:
                report_path = path.with_name("migration_report.json")
                try:
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    report = {}
                report.update(ok=True, from_schema=old_version, to_schema=SCHEMA_VERSION,
                              backup=str(backup) if backup else None,
                              migrated_at=datetime.now().astimezone().isoformat(),
                              money_policy="Catalogue prices retain exact CNY anchors for reversible currency conversion; existing selection snapshots are unchanged.")
                report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            conn.commit()
        except Exception as exc:
            conn.rollback()
            conn.close()
            if backup is not None:
                restore = sqlite3.connect(str(path))
                source = sqlite3.connect(str(backup))
                try:
                    source.backup(restore)
                finally:
                    source.close()
                    restore.close()
                path.with_name("migration_report.json").write_text(
                    json.dumps({"ok": False, "error": str(exc),
                                "backup": str(backup), "from_schema": old_version,
                                "to_schema": SCHEMA_VERSION,
                                "parse_failures": getattr(exc, "parse_failures", [])}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
            raise
    return conn


def _tag_id(name: str) -> str:
    digest = hashlib.sha1(name.casefold().encode("utf-8")).hexdigest()[:16]
    return "t_" + digest


def resolve_tag(conn: sqlite3.Connection, name: str):
    """Resolve current names and historic aliases without creating duplicate tags."""
    exact = conn.execute("SELECT * FROM param_tag WHERE name=? AND status<>'merged'", (name,)).fetchone()
    if exact is not None:
        return exact
    key = name.strip().casefold()
    for row in conn.execute("SELECT * FROM param_tag WHERE status<>'merged' ORDER BY sort_order,id"):
        if key in [str(v).casefold() for v in [row["name"], *json.loads(row["aliases"] or "[]")]]:
            return row
    return None


def _upsert_legacy_param(conn: sqlite3.Connection, table: str, owner_id: int,
                         name: str, raw_value: object, order: int,
                         failures: list[dict], migrating: bool = False) -> None:
    label = str(name)
    parsed = _param_values.parse_param_value(raw_value)
    if parsed is None:
        parsed = {"value_text": "" if raw_value is None else str(raw_value),
                  "value_num": None, "value_min": None, "value_max": None,
                  "unit": ""}
        failures.append({"table": table, "owner_id": owner_id,
                         "tag": label, "value": parsed["value_text"]})
    actual = (conn.execute("SELECT * FROM param_tag WHERE name=?", (label,)).fetchone()
              if migrating else resolve_tag(conn, label))
    if actual is None:
        tag_id = _tag_id(label)
        if conn.execute("SELECT 1 FROM param_tag WHERE id=?", (tag_id,)).fetchone():
            tag_id += "_" + hashlib.sha1(label.encode("utf-8")).hexdigest()[-8:]
        conn.execute("INSERT INTO param_tag(id,name) VALUES(?,?)", (tag_id, label))
        actual = conn.execute("SELECT * FROM param_tag WHERE id=?", (tag_id,)).fetchone()
    tag_id = actual["id"]
    conn.execute("UPDATE param_tag SET unit=? WHERE id=? AND unit=''",
                 (parsed["unit"], tag_id))
    if parsed["value_num"] is None and parsed["value_min"] is None and not parsed["unit"]:
        conn.execute("UPDATE param_tag SET data_type='text' WHERE id=? AND use_count=0",
                     (tag_id,))
    target = "product_param" if table == "products" else "variant_param"
    owner = "product_id" if target == "product_param" else "variant_id"
    conn.execute(
        f"INSERT OR IGNORE INTO {target}"
        f"({owner},tag_id,value_text,value_num,value_min,value_max,unit,sort_order)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (owner_id, tag_id, parsed["value_text"], parsed["value_num"],
         parsed["value_min"], parsed["value_max"], parsed["unit"], order))
    conn.execute("UPDATE param_tag SET use_count = use_count + 1 WHERE id = ?",
                 (tag_id,))


def _migrate_legacy_specs(conn: sqlite3.Connection, report_dir: Path) -> None:
    failures: list[dict] = []
    expected = {"products": 0, "product_variants": 0}
    # Runs inside connect()'s schema-and-data transaction.
    for table, key, owner, where in (
        ("products", "spec_json", "id", "spec_json IS NOT NULL"),
        ("product_variants", "spec_json", "id", "spec_json IS NOT NULL"),
    ):
        rows = conn.execute(f"SELECT {owner},{key} FROM {table} WHERE {where}").fetchall()
        for row in rows:
            spec = _load_json_obj(row[key])
            if row[key] not in (None, "", "{}") and not spec:
                failures.append({"table": table, "owner_id": row[owner],
                                 "error": "Invalid or empty JSON preserved in backup column",
                                 "value": row[key]})
            expected[table] += len(spec)
            if table == "product_variants":
                conn.execute("UPDATE product_variants SET spec_mode='override' WHERE id=?",
                             (row[owner],))
            for order, (name, value) in enumerate(spec.items()):
                _upsert_legacy_param(conn, table, int(row[owner]),
                                     name, value, order, failures, migrating=True)
            target, owner_col = ("product_param", "product_id") if table == "products" else ("variant_param", "variant_id")
            count = conn.execute(f"SELECT COUNT(*) FROM {target} WHERE {owner_col}=?", (row[owner],)).fetchone()[0]
            if count != len(spec):
                raise ValueError(f"Parameter count mismatch: {table} id={row[owner]} expected={len(spec)} actual={count}")
    conn.execute("UPDATE param_tag SET use_count = ("
                  "SELECT COUNT(*) FROM product_param p WHERE p.tag_id=param_tag.id) + ("
                  "SELECT COUNT(*) FROM variant_param v WHERE v.tag_id=param_tag.id)")
    for table, target in (("products", "product_param"), ("product_variants", "variant_param")):
        actual = conn.execute(f"SELECT COUNT(*) FROM {target}").fetchone()[0]
        if actual != expected[table]:
            raise ValueError(f"Parameter count mismatch in {target}: {expected[table]} != {actual}")
    report = {"ok": True, "migrated_at": datetime.now().astimezone().isoformat(),
              "product_param_count": conn.execute("SELECT COUNT(*) FROM product_param").fetchone()[0],
              "variant_param_count": conn.execute("SELECT COUNT(*) FROM variant_param").fetchone()[0],
              "parse_failures": failures}
    (report_dir / "migration_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


# 建表脚本至少要覆盖这些表才算「结构就绪」。
# 用它们做一次存在性校验，比「信任 user_version」多花一条只读查询，
# 换来的是库被外部动过（用户删表、从半个备份还原）时也能自愈。
_CORE_TABLES = ("albums", "products", "product_variants", "param_tag", "product_fts",
                "product_param", "variant_param", "model_tag", "currency_changes",
                "price_anchors",
                "pack_records", "images", "mobile_devices", "app_settings",
                "selection_orders", "selection_items", "profiles",
                "album_refs", "customers")


def _schema_outdated(conn: sqlite3.Connection) -> bool:
    """
    这个库是否还需要跑一遍建表/迁移。

    两个条件任一成立就重建一次（全部 DDL 都是幂等的，多跑无害）：
      1. user_version 落后或读不到（老库、刚创建的空文件）；
      2. 核心表缺任意一张（库被外部删过表 / 从残缺备份还原）。

    读取失败一律当作「需要建」，宁可多跑一次也不能漏建。
    """
    try:
        row = conn.execute("PRAGMA user_version").fetchone()
        current = int(row[0]) if row is not None else 0
    except sqlite3.Error:
        return True
    if current < SCHEMA_VERSION:
        return True

    try:
        marks = ",".join("?" * len(_CORE_TABLES))
        found = conn.execute(
            f"SELECT COUNT(*) FROM sqlite_master"
            f" WHERE type = 'table' AND name IN ({marks})",
            _CORE_TABLES,
        ).fetchone()
        return int(found[0] or 0) < len(_CORE_TABLES)
    except sqlite3.Error:
        return True



def init_db(db_path: Optional[Path] = None) -> None:
    """
    显式初始化。与 connect() 重复，但保留它作为迁移入口：
    以后加字段、建索引，迁移脚本挂在这里。
    """
    conn = connect(db_path)
    conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """
    显式事务。sqlite3 默认是隐式事务，出错容易只提交一半，
    这里用 BEGIN IMMEDIATE 立刻拿写锁，避免并发改币种互相覆盖。
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()


# ---------------------------------------------------------------- 查询

def get_album(conn: sqlite3.Connection, album_id: int) -> Album:
    row = conn.execute(
        "SELECT id, name, base_currency, rule_percent, show_price FROM albums WHERE id = ?",
        (album_id,),
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")
    return Album(
        id=row["id"],
        name=row["name"],
        base_currency=row["base_currency"],
        rule_percent=row["rule_percent"],
        show_price=bool(row["show_price"]),
    )


def require_price_edit(conn: sqlite3.Connection, album_id: int) -> None:
    row = conn.execute("SELECT show_price FROM albums WHERE id=?", (album_id,)).fetchone()
    if row is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")
    if not bool(row["show_price"]):
        raise MigrateError("PRICE_DISABLED", "本画册已关闭价格，重新打开后才能修改商品定价")


def require_product_price_edit(conn: sqlite3.Connection, product_id: int) -> None:
    row = conn.execute("SELECT album_id FROM products WHERE id=?", (product_id,)).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    require_price_edit(conn, int(row["album_id"]))


def set_album_show_price(conn: sqlite3.Connection, album_id: int, enabled: bool,
                         now: str = "") -> dict:
    get_album(conn, album_id)
    ts = now or _ts()
    conn.execute("UPDATE albums SET show_price=?, revision=revision+1, updated_at=? WHERE id=?",
                 (1 if enabled else 0, ts, album_id))
    if enabled:
        # Re-enabling the sole album switch also retires legacy per-item hiding.
        conn.execute("UPDATE products SET price_visible=1 WHERE album_id=?", (album_id,))
        conn.execute("UPDATE product_variants SET price_visible=1 WHERE product_id IN (SELECT id FROM products WHERE album_id=?)", (album_id,))
    return album_summary(conn, album_id)


def create_album(
    conn: sqlite3.Connection,
    name: str,
    base_currency: str,
    rule_percent: float = 0.0,
    folder_path: str = "",
    now: str = "",
) -> int:
    """新建画册。币种在这里定一次。"""
    if not base_currency or len(base_currency) != 3:
        raise MigrateError("BAD_CURRENCY", f"币种代码不合法：{base_currency!r}")
    ts = now or _ts()
    cur = conn.execute(
        "INSERT INTO albums (name, base_currency, rule_percent, folder_path, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (name, base_currency.upper(), rule_percent, (folder_path or "").strip(), ts, ts),
    )
    return int(cur.lastrowid)


def update_album(
    conn: sqlite3.Connection,
    album_id: int,
    name: Optional[str] = None,
    rule_percent: Optional[float] = None,
    folder_path: Optional[str] = None,
    now: str = "",
) -> dict:
    """
    改画册基本信息。None 表示「这一项不动」，与 update_product_prices 同一套约定。

    folder_path 允许传空串：那是「解绑文件夹」这个动作本身，
    与「不修改」必须能区分，否则用户没法把绑错的目录摘掉。
    """
    get_album(conn, album_id)          # 不存在就抛 NO_ALBUM

    sets: list[str] = []
    args: list = []
    if name is not None:
        clean = name.strip()
        if not clean:
            raise MigrateError("BAD_NAME", "画册名不能为空")
        sets.append("name = ?")
        args.append(clean)
    if rule_percent is not None:
        require_price_edit(conn, album_id)
        sets.append("rule_percent = ?")
        args.append(float(rule_percent))
    if folder_path is not None:
        sets.append("folder_path = ?")
        args.append(folder_path.strip())

    if not sets:
        return album_summary(conn, album_id)

    ts = now or _ts()
    sets.append("updated_at = ?")
    args.append(ts)
    args.append(album_id)
    conn.execute(f"UPDATE albums SET {', '.join(sets)} WHERE id = ?", args)
    bump_revision(conn, album_id, now=ts)
    return album_summary(conn, album_id)


def delete_album(conn: sqlite3.Connection, album_id: int) -> dict:
    """
    删一本画册，连带它的产品、型号、图片记录、改币种审计与打包记录。

    磁盘文件不在这里删：先落库、后清文件的顺序反过来会出现「文件删了但
    事务回滚」的坏结果（库里还指着一张不存在的图）。所以本函数只把
    「需要清哪些东西」如实带回，由接口在提交成功后处理。

    返回的 counts 直接用于界面确认框 —— 用户在点下删除之前就该知道
    自己要删掉多少个产品、多少张图，而不是删完才发现整册没了。
    """
    row = conn.execute(
        "SELECT id, name FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")

    n_products = conn.execute(
        "SELECT COUNT(*) AS n FROM products WHERE album_id = ?", (album_id,)
    ).fetchone()["n"]
    n_images = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE album_id = ?", (album_id,)
    ).fetchone()["n"]
    pack_rows = conn.execute(
        "SELECT pack_path FROM pack_records WHERE album_id = ?", (album_id,)
    ).fetchall()
    pack_paths = [r["pack_path"] for r in pack_rows if r["pack_path"]]

    # 外键 ON DELETE CASCADE 负责 products / product_variants / images /
    # currency_changes / pack_records 的级联。前提是连接上开了 foreign_keys，
    # connect() 每次都显式设了。
    conn.execute("DELETE FROM albums WHERE id = ?", (album_id,))

    return {
        "album_id": album_id,
        "name": row["name"],
        "products": int(n_products or 0),
        "images": int(n_images or 0),
        "packs": len(pack_rows),
        "pack_paths": pack_paths,
    }


def album_assets(conn: sqlite3.Connection, album_id: int) -> dict:
    """删除前预览用：这本画册会带走多少东西。不做任何写操作。"""
    get_album(conn, album_id)
    return {
        "album_id": album_id,
        "products": int(conn.execute(
            "SELECT COUNT(*) AS n FROM products WHERE album_id = ?", (album_id,)
        ).fetchone()["n"] or 0),
        "images": int(conn.execute(
            "SELECT COUNT(*) AS n FROM images WHERE album_id = ?", (album_id,)
        ).fetchone()["n"] or 0),
        "packs": int(conn.execute(
            "SELECT COUNT(*) AS n FROM pack_records WHERE album_id = ?", (album_id,)
        ).fetchone()["n"] or 0),
        "unclaimed": int(conn.execute(
            "SELECT COUNT(*) AS n FROM images WHERE album_id = ? AND product_id IS NULL",
            (album_id,),
        ).fetchone()["n"] or 0),
    }


def unpriced_count(conn: sqlite3.Connection, album_id: int) -> int:
    """
    还有多少「没法定价」的产品。

    判定表达式来自 pricing.UNPRICED_SQL —— 它是 Python 版 is_unpriced() 的
    SQL 等价物。这里和 album_summary / list_albums / category_index 共用同一段，
    四处各写一份的下场已经见过：型号都有价，底部却说未定价。
    """
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM products p"
        f" WHERE p.album_id = ? AND {_pricing.UNPRICED_SQL}",
        (album_id,),
    ).fetchone()
    return int(row["n"])


def list_prices(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    """
    整册产品 + 各自的价格与型号。

    型号一起带回来：产品列表要显示「6 个型号 · 起 ¥188」，
    分开查会变成 N+1（几十个产品就是几十次往返）。

    返回里额外挂了 final_cents / unpriced / variant_count（由 pricing.attach 计算），
    调用方直接用，不要再自己乘百分比 —— 定价只有一个实现。
    """
    rows = conn.execute(
        "SELECT id, sku, name, category, price_base_cents, price_override_cents,"
        " price_visible, spec_json, pricing_mode, lump_type, lump_price_cents,"
        " lump_min_cents, lump_max_cents, lump_note, updated_at, created_at, sort_order"
        " FROM products WHERE album_id = ? ORDER BY sort_order, id",
        (album_id,),
    ).fetchall()
    specs = _album_specs(conn, album_id)
    vmap = variants_map(conn, album_id, specs)
    out = []
    for r in rows:
        d = dict(r)
        raw = d.pop("spec_json", None)
        d["spec"] = specs.get(int(d["id"]), {})
        d["variants"] = vmap.get(int(d["id"]), [])
        out.append(d)

    # 终价与是否缺价由 pricing 统一算，挂在这批产品上供所有调用方复用。
    # 册级百分比属于画册，单独查一次比 JOIN 进上面那条 SELECT 更清楚。
    row = conn.execute(
        "SELECT rule_percent,base_currency FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    rule = float(row["rule_percent"] or 0) if row else 0.0
    return _pricing.attach(out, rule, row["base_currency"] if row else "CNY")


# ---------------------------------------------------------------- 改动追踪

def mark_dirty(conn: sqlite3.Connection, product_ids: list[int]) -> None:
    """
    把产品标记为「已改动、待打包」。
    不递增 album.revision —— 那由 bump_revision() 单独负责，
    因为一次操作可能改多个产品，但版本号只该加一次。
    """
    for pid in product_ids:
        conn.execute("UPDATE products SET dirty = 1 WHERE id = ?", (pid,))


def bump_revision(conn: sqlite3.Connection, album_id: int, now: str = "") -> int:
    """
    画册版本号 +1。任何会改变产出内容的写操作都必须调用它。
    漏调的后果是「改过了但界面显示已打包」，用户会发出过期画册。
    """
    ts = now or _ts()
    conn.execute(
        "UPDATE albums SET revision = revision + 1, updated_at = ? WHERE id = ?",
        (ts, album_id),
    )
    row = conn.execute(
        "SELECT revision FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    return int(row["revision"]) if row else 0


def album_summary(conn: sqlite3.Connection, album_id: int) -> dict:
    """
    列表页需要的一屏信息，用一条 SQL 拿全，避免 N+1。
    """
    row = conn.execute(
        """
        SELECT
            a.id, a.name, a.base_currency, a.rule_percent, a.folder_path,
            a.revision, a.packed_revision, a.packed_at, a.updated_at,
            a.cover_stored, a.cover_filename, a.logo_stored, a.logo_filename,
            a.custlogo_stored, a.custlogo_filename, a.kind, a.show_price,
            COUNT(p.id)                        AS product_count,
            SUM(CASE WHEN p.id IS NULL THEN 0
                     WHEN __UNPRICED__ THEN 1
                     ELSE 0 END)           AS unpriced_count,
            SUM(CASE WHEN p.dirty = 1 THEN 1 ELSE 0 END)
                                               AS dirty_count
        FROM albums a
        LEFT JOIN products p ON p.album_id = a.id
        WHERE a.id = ?
        GROUP BY a.id
        """.replace("__UNPRICED__", _pricing.UNPRICED_SQL),
        (album_id,),
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")
    return _summary_dict(row)


def list_albums(conn: sqlite3.Connection) -> list[dict]:
    """
    画册列表页。每本一行，带打包状态与未打包变更数。

    打包状态判定（三态）：
      never   从未打包过（packed_revision < 0）
      packed  已打包且之后没有改动（dirty_count = 0）
      dirty   打包后又改过（dirty_count > 0）
    注意用 dirty_count 而不是比较 revision，
    因为 revision 会因为改币种等批量操作跳号，脏标记更贴近真实内容差异。
    """
    rows = conn.execute(
        """
        SELECT
            a.id, a.name, a.base_currency, a.rule_percent, a.folder_path,
            a.revision, a.packed_revision, a.packed_at, a.updated_at,
            a.cover_stored, a.cover_filename, a.logo_stored, a.logo_filename,
            a.custlogo_stored, a.custlogo_filename, a.kind, a.show_price,
            COUNT(p.id)                        AS product_count,
            SUM(CASE WHEN p.id IS NULL THEN 0
                     WHEN __UNPRICED__ THEN 1
                     ELSE 0 END)           AS unpriced_count,
            SUM(CASE WHEN p.dirty = 1 THEN 1 ELSE 0 END)
                                               AS dirty_count
        FROM albums a
        LEFT JOIN products p ON p.album_id = a.id
        GROUP BY a.id
        ORDER BY a.updated_at DESC, a.id DESC
        """.replace("__UNPRICED__", _pricing.UNPRICED_SQL)
    ).fetchall()
    return [_summary_dict(r) for r in rows]


def _summary_dict(row: sqlite3.Row) -> dict:
    product_count = int(row["product_count"] or 0)
    unpriced = int(row["unpriced_count"] or 0)
    dirty = int(row["dirty_count"] or 0)
    packed_rev = int(row["packed_revision"])

    if packed_rev < 0:
        pack_state = "never"
    elif dirty > 0:
        pack_state = "dirty"
    else:
        pack_state = "packed"

    return {
        "id": row["id"],
        "name": row["name"],
        "show_price": bool(row["show_price"]),
        "base_currency": row["base_currency"],
        "rule_percent": row["rule_percent"],
        "folder_path": row["folder_path"] or "",
        "product_count": product_count,
        "unpriced_count": unpriced,
        "dirty_count": dirty,
        "revision": int(row["revision"]),
        "packed_revision": packed_rev,
        "packed_at": row["packed_at"],
        "updated_at": row["updated_at"],
        "pack_state": pack_state,
        # 封面 / LOGO 只给「有没有」与展示用文件名，不给落盘路径。
        # 路径是数据目录的内部结构，界面拿到也没用，只会给将来的
        # 「拼路径」写法留下把柄。取图统一走 /api/albums/{id}/cover 这类接口。
        "cover": {
            "uploaded": bool(row["cover_stored"]),
            "filename": row["cover_filename"] or "",
        },
        "logo": {
            "uploaded": bool(row["logo_stored"]),
            "filename": row["logo_filename"] or "",
        },
        # 客户 LOGO 与品牌 LOGO 是两样东西，必须分开报。
        # 只报品牌 logo 的话，界面上「有没有设客户 logo」永远显示未上传 ——
        # 而这个字段在画册设置菜单里是有独立入口的。
        "custlogo": {
            "uploaded": bool(row["custlogo_stored"]),
            "filename": row["custlogo_filename"] or "",
        },
        # 画册类型。包装盒画册（packaging）是唯一会出现「从其他画册调用产品」
        # 入口的类型；其余一律 normal。未知值回落 normal，不让脏数据卡死界面。
        "kind": ((row["kind"] or "").strip()
                 if (row["kind"] or "").strip() in ALBUM_KINDS else "normal"),
    }


# ------------------------------------------------- 册级品牌资源（封面 / LOGO）

def get_album_assets(conn: sqlite3.Connection, album_id: int) -> dict:
    """读封面与两个 LOGO 的落盘名。没有就是空串，不是 None —— 少一种状态。"""
    row = conn.execute(
        "SELECT cover_stored, cover_filename,"
        " logo_stored, logo_filename,"
        " custlogo_stored, custlogo_filename"
        " FROM albums WHERE id = ?",
        (album_id,),
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")
    return {
        "cover": {
            "stored": row["cover_stored"] or "",
            "filename": row["cover_filename"] or "",
        },
        "logo": {
            "stored": row["logo_stored"] or "",
            "filename": row["logo_filename"] or "",
        },
        "custlogo": {
            "stored": row["custlogo_stored"] or "",
            "filename": row["custlogo_filename"] or "",
        },
    }


def set_album_asset(
    conn: sqlite3.Connection,
    album_id: int,
    kind: str,
    stored: str,
    filename: str,
    now: str = "",
) -> dict:
    """
    写一条品牌资源记录，返回被替换掉的旧落盘名（调用方负责删旧文件）。

    为什么返回旧名而不是在这里删文件
    --------------------------------
    删盘不在事务内，也不该在事务内：DELETE 成功、事务回滚、文件却已经没了，
    库会指向一张不存在的图。所以这里只改库，旧文件由路由在事务提交后再删。

    **不动 revision、不置 dirty**：封面与 LOGO 不进分享包，
    改它们不该让「已打包」变成「有未打包变更」——
    否则用户换一张 logo 就得重打一次 90MB 的包。
    """
    if kind == "cover":
        cols = ("cover_stored", "cover_filename")
    elif kind == "logo":
        cols = ("logo_stored", "logo_filename")
    elif kind == "custlogo":
        cols = ("custlogo_stored", "custlogo_filename")
    else:
        raise MigrateError("BAD_KIND", f"未知资源类型 {kind}")

    cur = conn.execute(
        f"SELECT {cols[0]} FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    if cur is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")
    old = cur[0] or ""

    ts = now or _ts()
    conn.execute(
        f"UPDATE albums SET {cols[0]} = ?, {cols[1]} = ?, updated_at = ?"
        f" WHERE id = ?",
        (stored, filename, ts, album_id),
    )
    return {
        "album_id": album_id,
        "kind": kind,
        "stored": stored,
        "filename": filename,
        "replaced": old,
        "updated_at": ts,
    }


def clear_album_asset(
    conn: sqlite3.Connection,
    album_id: int,
    kind: str,
    now: str = "",
) -> dict:
    """清空一条品牌资源，返回原落盘名（路由负责删文件）。"""
    return set_album_asset(conn, album_id, kind, "", "", now)


# ------------------------------------------------- 个人身份（多档名片）
#
# 单据表头上「谁在卖」的这组信息。允许存在多张，其中一张为默认。
# 同一个人拿不同画册谈不同客户时用同一张名片，所以是应用级而非册级。

#: 身份的可写字段。顺序即界面上的排列顺序（姓名→职位→公司→电话→WhatsApp）。
PROFILE_FIELDS = ("name", "title", "company", "phone", "whatsapp", "email")

#: PI 专用字段（1.3.0）。与 PROFILE_FIELDS 分开：
#: 名片「有没有内容」只看 PROFILE_FIELDS —— 一个人只填了银行账号、
#: 没填姓名，那不算一张能用的名片，表头仍然是空的。
#: 但 PI 上这些要单独判空，逐栏决定印不印。
PROFILE_PI_FIELDS = ("address", "pay_terms", "lead_time", "validity",
                     "bank_name", "bank_account", "bank_account_name",
                     "bank_swift")

#: 各字段的长度上限。这些文本会原样进客户看到的 HTML，
#: 不截断的话一个粘贴事故就能把表头撑成三行。
PROFILE_MAX_LEN = {"name": 60, "title": 60, "company": 120, "address": 500,
                   "phone": 40, "whatsapp": 40, "email": 120,
                   # 条款是整句，给宽一点；账户名/银行名与公司名同量级。
                   "pay_terms": 200, "lead_time": 60, "validity": 60,
                   "bank_name": 120, "bank_account": 60,
                   "bank_account_name": 120, "bank_swift": 40}


def _profile_dict(row: sqlite3.Row) -> dict:
    keys = PROFILE_FIELDS + PROFILE_PI_FIELDS
    d = {k: (row[k] or "") for k in keys}
    d["stamp_data"] = row["stamp_data"] or ""
    d["id"] = int(row["id"])
    d["is_default"] = bool(row["is_default"])
    d["sort_order"] = int(row["sort_order"])
    d["created_at"] = row["created_at"]
    d["updated_at"] = row["updated_at"]
    # 只要有一项填了，这张名片就有内容。全空的名片没有展示价值，
    # 界面据此决定是否显示「还没填」提示，而不是拿 6 个空串去拼表头。
    d["filled"] = any(d[k] for k in PROFILE_FIELDS)
    # PI 条款是否齐全：付款方式 + 任一银行字段。界面据此提示
    # 「这张 PI 还没有收款信息」，不必等导出后才发现。
    d["has_bank"] = any(d[k] for k in PROFILE_PI_FIELDS[3:])
    return d


def list_profiles(conn: sqlite3.Connection) -> list[dict]:
    """全部身份，默认的排最前，其余按 sort_order。"""
    rows = conn.execute(
        "SELECT * FROM profiles ORDER BY is_default DESC, sort_order, id"
    ).fetchall()
    return [_profile_dict(r) for r in rows]


def get_profile(conn: sqlite3.Connection, profile_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PROFILE", f"身份 {profile_id} 不存在")
    return _profile_dict(row)


def default_profile(conn: sqlite3.Connection) -> Optional[dict]:
    """
    当前默认身份。一张都没有时返回 None —— 这是合法状态（还没建名片），
    不该抛错：新装用户第一次打开单据页就会走到这里。
    """
    row = conn.execute(
        "SELECT * FROM profiles WHERE is_default = 1 LIMIT 1"
    ).fetchone()
    if row is not None:
        return _profile_dict(row)
    # 兜底：有记录但没标默认（老库迁移、或用户手工改过 SQL）。
    # 与其返回 None 让表头空着，不如用最早建的那张。
    row = conn.execute(
        "SELECT * FROM profiles ORDER BY id LIMIT 1"
    ).fetchone()
    return _profile_dict(row) if row is not None else None


def _clear_default(conn: sqlite3.Connection, except_id: int = 0) -> None:
    """把除 except_id 以外的默认标记清掉。部分唯一索引要求先清后设。"""
    conn.execute(
        "UPDATE profiles SET is_default = 0 WHERE is_default = 1 AND id != ?",
        (int(except_id),),
    )


def create_profile(
    conn: sqlite3.Connection,
    name: str = "",
    title: str = "",
    company: str = "",
    phone: str = "",
    whatsapp: str = "",
    email: str = "",
    is_default: bool = False,
    now: str = "",
    **pi_fields: str,
) -> dict:
    """
    新建一张名片。

    第一张名片自动成为默认 —— 否则用户建完发现单据表头还是空的，
    还得再点一次「设为默认」，这一步没有任何信息量。

    pi_fields 收 PI 条款 / 收款信息（pay_terms、bank_name 等）。
    用 **kwargs 而不是再列七个具名参数：它们全是同一种东西（可空文本），
    逐个列出来只会让签名变成一堵墙，调用处还得记顺序。
    未知键直接忽略 —— 前端多传一个字段不该让建名片失败。
    """
    ts = now or _ts()
    vals = {
        "name": (name or "").strip(),
        "title": (title or "").strip(),
        "company": (company or "").strip(),
        "phone": (phone or "").strip(),
        "whatsapp": (whatsapp or "").strip(),
        "email": (email or "").strip(),
    }
    for k in PROFILE_PI_FIELDS:
        vals[k] = (pi_fields.get(k) or "").strip()
    vals = {k: v[:PROFILE_MAX_LEN[k]] for k, v in vals.items()}

    existing = conn.execute("SELECT COUNT(*) AS n FROM profiles").fetchone()["n"]
    make_default = bool(is_default) or int(existing) == 0
    if make_default:
        _clear_default(conn)

    order = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS n FROM profiles"
    ).fetchone()["n"]
    cols = PROFILE_FIELDS + PROFILE_PI_FIELDS
    cur = conn.execute(
        f"INSERT INTO profiles ({', '.join(cols)},"
        " is_default, sort_order, created_at, updated_at)"
        f" VALUES ({', '.join('?' * len(cols))}, ?, ?, ?, ?)",
        tuple(vals[k] for k in cols)
        + (1 if make_default else 0, int(order) + 1, ts, ts),
    )
    return get_profile(conn, int(cur.lastrowid))


def update_profile(
    conn: sqlite3.Connection,
    profile_id: int,
    name: Optional[str] = None,
    title: Optional[str] = None,
    company: Optional[str] = None,
    phone: Optional[str] = None,
    whatsapp: Optional[str] = None,
    email: Optional[str] = None,
    now: str = "",
    **pi_fields: Optional[str],
) -> dict:
    """改身份。None = 不动；空串是合法的「清掉」（与选购单备注同一约定）。"""
    get_profile(conn, profile_id)          # 不存在 → NO_PROFILE
    pairs: list[tuple[str, Optional[str]]] = [
        ("name", name), ("title", title), ("company", company),
        ("phone", phone), ("whatsapp", whatsapp), ("email", email),
    ]
    pairs += [(k, pi_fields.get(k)) for k in PROFILE_PI_FIELDS]
    sets: list[str] = []
    args: list = []
    for key, val in pairs:
        if val is None:
            continue
        sets.append(f"{key} = ?")
        args.append((val or "").strip()[:PROFILE_MAX_LEN[key]])
    if not sets:
        return get_profile(conn, profile_id)
    sets.append("updated_at = ?")
    args.append(now or _ts())
    args.append(profile_id)
    conn.execute(f"UPDATE profiles SET {', '.join(sets)} WHERE id = ?", args)
    return get_profile(conn, profile_id)


def set_default_profile(conn: sqlite3.Connection, profile_id: int,
                        now: str = "") -> dict:
    """把某张名片设为默认。先清其它张，满足部分唯一索引。"""
    get_profile(conn, profile_id)
    _clear_default(conn, except_id=profile_id)
    conn.execute(
        "UPDATE profiles SET is_default = 1, updated_at = ? WHERE id = ?",
        (now or _ts(), profile_id),
    )
    return get_profile(conn, profile_id)


def delete_profile(conn: sqlite3.Connection, profile_id: int,
                   now: str = "") -> dict:
    """
    删身份。若删的是默认张，自动把最早建的另一张提为默认。

    不自动顶替的话，用户删掉唯一的名片后单据表头突然一片空白，
    但界面上看不出「为什么空」—— 它看起来像功能坏了。
    引用它的单据由外键置 NULL（回落到默认），不会留下悬空 id。
    """
    row = conn.execute(
        "SELECT * FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PROFILE", f"身份 {profile_id} 不存在")
    was_default = bool(row["is_default"])

    conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
    promoted = 0
    if was_default:
        nxt = conn.execute(
            "SELECT id FROM profiles ORDER BY sort_order, id LIMIT 1"
        ).fetchone()
        if nxt is not None:
            promoted = int(nxt["id"])
            conn.execute(
                "UPDATE profiles SET is_default = 1, updated_at = ? WHERE id = ?",
                (now or _ts(), promoted),
            )
    return {"deleted": profile_id, "promoted": promoted}


def mark_packed(
    conn: sqlite3.Connection,
    album_id: int,
    product_count: int,
    size_bytes: Optional[int] = None,
    pack_path: str = "",
    now: str = "",
) -> dict:
    """
    打包成功：清空所有脏标记，记下已打包版本。
    必须在同一事务里与「生成包」一起提交——包生成了但标记没清，
    下次会重复打包；标记清了但包没生成，用户会以为已是最新。
    """
    ts = now or _ts()
    album = get_album(conn, album_id)
    row = conn.execute(
        "SELECT revision FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    rev = int(row["revision"])

    conn.execute(
        "UPDATE products SET dirty = 0 WHERE album_id = ?", (album_id,)
    )
    conn.execute(
        "UPDATE albums SET packed_revision = ?, packed_at = ? WHERE id = ?",
        (rev, ts, album_id),
    )
    conn.execute(
        "INSERT INTO pack_records"
        " (album_id, revision, product_count, blocked, blockers, size_bytes, pack_path, created_at)"
        " VALUES (?, ?, ?, 0, '', ?, ?, ?)",
        (album_id, rev, product_count, size_bytes, pack_path, ts),
    )
    return {
        "album_id": album_id,
        "revision": rev,
        "packed_at": ts,
        "product_count": product_count,
        "base_currency": album.base_currency,
    }


def record_blocked_pack(
    conn: sqlite3.Connection,
    album_id: int,
    blockers: list,
    product_count: int = 0,
    now: str = "",
) -> None:
    """
    被打包检查拦下时也留一条记录。
    这样「为什么上次没打包成功」有据可查，而不是只在前端一闪而过。
    不修改 packed_revision —— 没打出包就不算打包过。
    """
    import json as _json
    ts = now or _ts()
    conn.execute(
        "INSERT INTO pack_records"
        " (album_id, revision, product_count, blocked, blockers, size_bytes, created_at)"
        " VALUES (?, (SELECT revision FROM albums WHERE id = ?), ?, 1, ?, NULL, ?)",
        (album_id, album_id, product_count, _json.dumps(blockers, ensure_ascii=False), ts),
    )


def latest_pack_record(conn: sqlite3.Connection, album_id: int) -> Optional[dict]:
    """最近一次真正生成成功（未被拦下）的打包记录。下载按它找文件。"""
    row = conn.execute(
        "SELECT * FROM pack_records WHERE album_id = ? AND blocked = 0"
        " ORDER BY id DESC LIMIT 1",
        (album_id,),
    ).fetchone()
    return dict(row) if row else None


def list_pack_records(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM pack_records WHERE album_id = ? ORDER BY id DESC",
        (album_id,),
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- 产品写入

def next_product_sort(conn: sqlite3.Connection, album_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS n FROM products WHERE album_id = ?",
        (album_id,),
    ).fetchone()
    return int(row["n"]) + 1


def auto_sku(conn: sqlite3.Connection, album_id: int) -> str:
    """
    给「先建一个空产品再填内容」的场景生成占位型号：NEW001、NEW002…

    为什么不让 create_product 自己兜底
    ----------------------------------
    批量导入时空型号是明确的错（文件夹名没解析出来），必须报错让人去修；
    而手工新增时用户只想了名字、没想型号，此时报错等于逼他先编一个。
    两种意图不同，所以在调用方决定，不塞进 create_product 里。
    """
    existing = {
        (r["sku"] or "").strip()
        for r in conn.execute(
            "SELECT sku FROM products WHERE album_id = ?", (album_id,)
        ).fetchall()
    }
    i = 1
    while f"NEW{i:03d}" in existing:
        i += 1
    return f"NEW{i:03d}"


def create_product(
    conn: sqlite3.Connection,
    album_id: int,
    sku: str,
    name: str = "",
    price_base_cents: Optional[int] = None,
    sort_order: Optional[int] = None,
    category: str = "",
    spec: Optional[dict] = None,
    now: str = "",
) -> int:
    """
    建一个产品。批量导入用，所以不递增版本号 —— 一次导入建 40 个产品，
    revision 只该 +1，由调用方在整批结束时调 bump_revision。

    新建的产品 dirty=1（还没打包过），与「新增即待打包」的语义一致。
    录入价留空：导入只负责把图放进来，价格必须人来填。
    """
    if price_base_cents is not None:
        require_price_edit(conn, album_id)
    sku = (sku or "").strip()
    if not sku:
        raise MigrateError("BAD_SKU", "型号不能为空")

    exists = conn.execute(
        "SELECT id FROM products WHERE album_id = ? AND sku = ?",
        (album_id, sku),
    ).fetchone()
    if exists:
        raise MigrateError(
            "SKU_EXISTS", f"型号 {sku} 已存在",
            f"产品 id {exists['id']}",
        )

    ts = now or _ts()
    order = next_product_sort(conn, album_id) if sort_order is None else sort_order
    cur = conn.execute(
        "INSERT INTO products"
        " (album_id, sku, name, category, price_base_cents, sort_order, dirty,"
        "  spec_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
        (album_id, sku, name or sku, (category or "").strip(),
         price_base_cents, order,
         "{}", ts, ts),
    )
    product_id = int(cur.lastrowid)
    set_price_anchor(conn, "product", product_id, "price_base_cents", price_base_cents, get_album(conn, album_id).base_currency)
    _replace_params(conn, "product_param", "product_id", product_id, spec or {})
    return product_id


PRODUCT_COLS = ("id, album_id, sku, name, category, created_at, updated_at, price_base_cents,"
                " price_override_cents, price_visible, sort_order, dirty, spec_json,"
                " pricing_mode, lump_type, lump_price_cents, lump_min_cents,"
                " lump_max_cents, lump_note")


def _product_dict(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict:
    d = dict(row)
    raw = d.pop("spec_json", None)
    d["spec"] = (_read_params(conn, "product_param", "product_id", int(d["id"]), raw)
                  if conn is not None else _load_json_obj(raw))
    return d


def _read_params(conn: sqlite3.Connection, table: str, owner_col: str,
                 owner_id: int, fallback: object = None) -> dict:
    rows = conn.execute(
        f"SELECT t.name,p.value_text FROM {table} p JOIN param_tag t ON t.id=p.tag_id"
        f" WHERE p.{owner_col}=? ORDER BY p.sort_order,t.name", (owner_id,)
    ).fetchall()
    if rows:
        return {r["name"]: r["value_text"] for r in rows}
    return {}


def _replace_params(conn: sqlite3.Connection, table: str, owner_col: str,
                    owner_id: int, spec: dict) -> None:
    conn.execute(f"DELETE FROM {table} WHERE {owner_col}=?", (owner_id,))
    for order, (name, value) in enumerate((spec or {}).items()):
        _upsert_legacy_param(conn, "products" if table == "product_param"
                             else "product_variants", owner_id, name, value,
                             order, [])
    conn.execute("UPDATE param_tag SET use_count = ("
                  "SELECT COUNT(*) FROM product_param p WHERE p.tag_id=param_tag.id) + ("
                  "SELECT COUNT(*) FROM variant_param v WHERE v.tag_id=param_tag.id)")


def product_spec(conn: sqlite3.Connection, product_id: int) -> dict:
    row = conn.execute("SELECT spec_json FROM products WHERE id=?", (product_id,)).fetchone()
    return _read_params(conn, "product_param", "product_id", product_id,
                        row["spec_json"] if row else None)


def get_product(conn: sqlite3.Connection, product_id: int) -> dict:
    row = conn.execute(
        f"SELECT {PRODUCT_COLS} FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    product = _product_dict(row, conn)
    product["variants"] = list_variants(conn, product_id)
    album = get_album(conn, product["album_id"])
    _pricing.attach([product], album.rule_percent, album.base_currency)
    return product


def update_product_info(
    conn: sqlite3.Connection,
    product_id: int,
    sku: Optional[str] = None,
    name: Optional[str] = None,
    category: Optional[str] = None,
    spec: Optional[dict] = None,
    now: str = "",
) -> dict:
    """
    改产品的文字信息（型号 / 名称 / 品类 / 参数）。

    与 update_product_prices 分开：价格是钱，改一次就要留审计痕迹；
    文案改错字是日常操作，混在一个接口里会让「改错别字」也走到价格校验上。

    spec 传 {} 表示清空参数表（这是合法意图：导入时套错了模板）。
    """
    row = conn.execute(
        "SELECT album_id, sku FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    album_id = int(row["album_id"])

    sets: list[str] = []
    args: list = []

    if sku is not None:
        clean = sku.strip()
        if not clean:
            raise MigrateError("BAD_SKU", "型号不能为空")
        dup = conn.execute(
            "SELECT id FROM products WHERE album_id = ? AND sku = ? AND id <> ?",
            (album_id, clean, product_id),
        ).fetchone()
        if dup:
            raise MigrateError("SKU_EXISTS", f"型号 {clean} 已存在",
                               f"产品 id {dup['id']}")
        sets.append("sku = ?")
        args.append(clean)

    if name is not None:
        sets.append("name = ?")
        args.append(name.strip())
    if category is not None:
        sets.append("category = ?")
        args.append(category.strip())
    if spec is not None:
        _replace_params(conn, "product_param", "product_id", product_id, spec or {})
        sets.append("spec_json = spec_json")

    if not sets:
        return {"product": get_product(conn, product_id), "changed": 0,
                "album_id": album_id}

    ts = now or _ts()
    sets.append("dirty = 1")
    sets.append("updated_at = ?")
    args.append(ts)
    args.append(product_id)
    conn.execute(f"UPDATE products SET {', '.join(sets)} WHERE id = ?", args)
    bump_revision(conn, album_id, now=ts)

    return {"product": get_product(conn, product_id), "changed": 1,
            "album_id": album_id}


def update_product_pricing(conn: sqlite3.Connection, product_id: int,
                           body: dict, now: str = "") -> dict:
    require_product_price_edit(conn, product_id)
    mode = body.get("pricing_mode")
    if "pricing_mode" in body and mode not in ("per_variant", "lump_sum"):
        raise MigrateError("BAD_PRICING_MODE", "未知报价模式")
    kind = body.get("lump_type")
    if kind is not None and kind not in ("fixed", "range", "negotiable"):
        raise MigrateError("BAD_LUMP_TYPE", "未知总报价类型")
    row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    allowed = ("pricing_mode", "lump_type", "lump_price_cents", "lump_min_cents",
               "lump_max_cents", "lump_note")
    sets, args = [], []
    for key in allowed:
        if key in body:
            value = body[key]
            if key == "lump_note" and not isinstance(value, str):
                raise MigrateError("BAD_NOTE", "报价说明必须为文本")
            if key.endswith("_cents") and value is not None:
                if type(value) is not int or value < 0:
                    raise MigrateError("BAD_PRICE", "报价必须为非负整数分")
            if value != row[key]:
                sets.append(f"{key}=?")
                args.append(value)
    full = dict(row)
    full.update(body)
    if full.get("lump_type") == "range" and full.get("lump_min_cents") is not None and full.get("lump_max_cents") is not None:
        if int(full["lump_min_cents"]) > int(full["lump_max_cents"]):
            raise MigrateError("BAD_RANGE", "最低报价不能超过最高报价")
    if not sets:
        return {"product": get_product(conn, product_id), "changed": 0,
                "album_id": int(row["album_id"])}
    currency = get_album(conn, int(row["album_id"])).base_currency
    for field in ("lump_price_cents", "lump_min_cents", "lump_max_cents"):
        if field in body and any(item.split("=")[0] == field for item in sets):
            set_price_anchor(conn, "product", product_id, field, body[field], currency)
    ts = now or _ts()
    sets += ["dirty=1", "updated_at=?"]
    args += [ts, product_id]
    conn.execute(f"UPDATE products SET {','.join(sets)} WHERE id=?", args)
    bump_revision(conn, int(row["album_id"]), now=ts)
    return {"product": get_product(conn, product_id), "changed": 1,
            "album_id": int(row["album_id"])}


# ---------------------------------------------------------------- 型号（变体）

def _load_json_obj(raw) -> dict:
    """
    把库里的 JSON 文本读成字典。坏数据一律当空对象。

    宁可少显示几个参数，也不能让一行坏 JSON 把整页产品列表打崩 ——
    这是导入来的数据，历史上出现过半截截断的 spec_json。
    """
    if not raw:
        return {}
    try:
        v = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return v if isinstance(v, dict) else {}


def _load_json_list(raw) -> list:
    if not raw:
        return []
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    return [str(item) for item in value if isinstance(item, str)] if isinstance(value, list) else []


VARIANT_COLS = ("id, product_id, code, name, barcode, min_qty, price_tiers_json, price_base_cents, price_override_cents,"
                " price_visible, sort_order, dirty, spec_mode,"
                " CASE WHEN spec_mode='inherit' THEN NULL ELSE ("
                "SELECT json_group_object(t.name,vp.value_text) FROM variant_param vp "
                "JOIN param_tag t ON t.id=vp.tag_id WHERE vp.variant_id=product_variants.id) END AS spec_json")


def _variant_dict(row: sqlite3.Row, conn: sqlite3.Connection | None = None) -> dict:
    # 老库补列前查出来的 row 可能没有 spec_json，取不到就当「跟随产品级」。
    try:
        raw = row["spec_json"]
    except (IndexError, KeyError):
        raw = None
    # name 是 1.2.0 才加的列，同样要兜住「老 row 没有这一列」。
    try:
        name = row["name"] or ""
    except (IndexError, KeyError):
        name = ""
    result = {
        "id": int(row["id"]),
        "product_id": int(row["product_id"]),
        "code": row["code"] or "",
        "name": name,
        "barcode": row["barcode"] if "barcode" in row.keys() else "",
        "min_qty": row["min_qty"] if "min_qty" in row.keys() else None,
        "price_tiers": json.loads(row["price_tiers_json"]) if "price_tiers_json" in row.keys() else [],
        "spec_mode": row["spec_mode"] if "spec_mode" in row.keys() else "inherit",
        "price_base_cents": row["price_base_cents"],
        "price_override_cents": row["price_override_cents"],
        "price_visible": bool(row["price_visible"]),
        "sort_order": int(row["sort_order"]),
        "dirty": int(row["dirty"]),
        # None = 跟随产品级参数，不是「空参数」。前端要靠这个区分
        # 「这个型号没设参数（跟着产品走）」和「这个型号明确没有参数」。
        "spec": None if raw is None else _load_json_obj(raw),
    }
    try:
        spec_mode = row["spec_mode"]
    except (IndexError, KeyError):
        spec_mode = "override" if raw is not None else "inherit"
    if conn is not None:
        result["spec"] = (_read_params(conn, "variant_param", "variant_id",
                                       result["id"], raw)
                          if spec_mode in ("override", "overlay") else None)
    if spec_mode == "overlay" and conn is not None:
        result["param_overrides"] = dict(result["spec"] or {})
        result["spec"] = {**product_spec(conn, result["product_id"]), **(result["spec"] or {})}
    return result


def effective_spec(product_spec: Optional[dict], variant_spec: Optional[dict]) -> dict:
    """
    型号最终展示的参数表。

    NULL 跟随产品级，设过就是自己的完整表 —— 不做键级合并
    --------------------------------------------------
    键级合并（产品级打底、型号同名键盖掉）看起来更省事，但它让
    「跟随产品」和「参数全空」变成同一个结果：型号表是 {} 时合并出来
    仍是产品级的参数，用户把某个型号的参数全删了，界面上参数又长回来了。

    整体替换没有这个歧义，代价是型号参数是产品级的一份副本。
    这份副本由前端在用户第一次编辑该型号参数时自动铺好（见 openVariantSpec），
    不需要人手工抄。之后产品级参数再变，这个型号不跟着变 —— 这是
    「我已经为这个型号单独定过参数」应有的行为，不是 bug。
    """
    if variant_spec is None:
        return dict(product_spec or {})
    return dict(variant_spec)


def list_variants(conn: sqlite3.Connection, product_id: int) -> list[dict]:
    rows = conn.execute(
        f"SELECT {VARIANT_COLS} FROM product_variants"
        " WHERE product_id = ? ORDER BY sort_order, id",
        (product_id,),
    ).fetchall()
    return [_variant_dict(r, conn) for r in rows]


def _album_specs(conn, album_id):
    out = {}
    for r in conn.execute("SELECT x.product_id,t.name,x.value_text FROM product_param x JOIN param_tag t ON t.id=x.tag_id "
                          "JOIN products p ON p.id=x.product_id WHERE p.album_id=? ORDER BY x.sort_order,t.sort_order", (album_id,)):
        out.setdefault(r[0], {})[r[1]] = r[2]
    return out


def variants_map(conn: sqlite3.Connection, album_id: int, specs=None) -> dict[int, list[dict]]:
    """
    整册的型号表，一次查完。

    产品页要一次画完几十个产品的型号与起价，逐个产品查会变成 N+1；
    这和 image_map 是同一个理由。
    """
    rows = conn.execute(
        f"SELECT {VARIANT_COLS} FROM product_variants"
        " WHERE product_id IN (SELECT id FROM products WHERE album_id = ?)"
        " ORDER BY product_id, sort_order, id",
        (album_id,),
    ).fetchall()
    out: dict[int, list[dict]] = {}
    specs = _album_specs(conn, album_id) if specs is None else specs
    for r in rows:
        v = _variant_dict(r)
        if v["spec_mode"] == "overlay":
            v["param_overrides"] = dict(v["spec"] or {})
            v["spec"] = {**specs.get(v["product_id"], {}), **(v["spec"] or {})}
        out.setdefault(int(r["product_id"]), []).append(v)
    return out


def _next_variant_sort(conn: sqlite3.Connection, product_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS n FROM product_variants"
        " WHERE product_id = ?",
        (product_id,),
    ).fetchone()
    return int(row["n"]) + 1


def create_variant(
    conn: sqlite3.Connection,
    product_id: int,
    code: str,
    price_base_cents: Optional[int] = None,
    price_override_cents: Optional[int] = None,
    spec: Optional[dict] = None,
    now: str = "",
    name: str = "",
    price_tiers: Optional[list[dict]] = None,
) -> int:
    """
    给产品加一个型号。型号名在同一产品下必须唯一。

    价格允许为空：先建好型号把报价留到后面填，是实际工作里的常态；
    空价会在打包前被 unpriced_count 拦下，不会漏出去。

    spec 省略（None）表示「跟随产品级参数」，空对象 {} 表示
    「这个型号明确没有参数」。两者都要能表达，所以库里存 NULL / '{}' 两种值，
    不能统一写成 '{}' —— 否则用户清空某个型号的参数后，界面会显示成
    「跟随产品」，参数又冒出来了。
    """
    code = (code or "").strip()
    if not code:
        raise MigrateError("BAD_VARIANT_CODE", "型号不能为空")

    row = conn.execute(
        "SELECT album_id FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    album_id = int(row["album_id"])
    if price_base_cents is not None or price_override_cents is not None:
        require_price_edit(conn, album_id)
    tiers = normalize_price_tiers(price_tiers)
    if tiers:
        require_price_edit(conn, album_id)

    dup = conn.execute(
        "SELECT id FROM product_variants WHERE product_id = ? AND code = ?",
        (product_id, code),
    ).fetchone()
    if dup:
        raise MigrateError("VARIANT_EXISTS", f"型号 {code} 已存在",
                           f"型号 id {dup['id']}")

    ts = now or _ts()
    next_tag = conn.execute(
        "SELECT COALESCE(MAX(sort_order),-1)+1 FROM model_tag WHERE album_id=?",
        (album_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT OR IGNORE INTO model_tag(album_id,code,sort_order,created_at) VALUES(?,?,?,?)",
        (album_id, code, int(next_tag), ts),
    )
    spec_json = None
    spec_mode = "inherit" if spec is None else "override"
    cur = conn.execute(
        "INSERT INTO product_variants"
        " (product_id, code, name, price_base_cents, price_override_cents,"
        "  price_visible, sort_order, dirty, spec_json, spec_mode, price_tiers_json, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 1, ?, 1, ?, ?, ?, ?, ?)",
        (product_id, code, (name or "").strip(), price_base_cents,
         price_override_cents, _next_variant_sort(conn, product_id), spec_json,
         spec_mode, json.dumps(tiers, ensure_ascii=False), ts, ts),
    )
    # 产品本身也脏了：画册内容变了，打包状态必须回到「有未打包变更」
    variant_id = int(cur.lastrowid)
    currency = get_album(conn, album_id).base_currency
    set_price_anchor(conn, "variant", variant_id, "price_base_cents", price_base_cents, currency)
    set_price_anchor(conn, "variant", variant_id, "price_override_cents", price_override_cents, currency)
    if spec is not None:
        _replace_params(conn, "variant_param", "variant_id", variant_id, spec)
    conn.execute("UPDATE products SET dirty = 1, updated_at = ? WHERE id = ?",
                 (ts, product_id))
    bump_revision(conn, album_id, now=ts)
    return variant_id


def update_variant(
    conn: sqlite3.Connection,
    variant_id: int,
    code: Optional[str] = None,
    price_base_cents: Optional[int] = None,
    price_override_cents: Optional[int] = None,
    clear_price: bool = False,
    clear_override: bool = False,
    price_visible: Optional[bool] = None,
    spec: Optional[dict] = None,
    clear_spec: bool = False,
    now: str = "",
    name: Optional[str] = None,
    price_tiers: Optional[list[dict]] = None,
) -> dict:
    """
    改型号名、价格或参数。None = 这一项不动；clear_* = True 才会清空。

    清空和「不传」必须分开：JSON 里两者都表现为 None，
    而「这个型号还没定价」是一个必须能表达的状态（打包要拦它）。

    spec 有两个方向要分清：
      spec={...}     写入型号自己的参数表
      spec={}        型号明确没有参数（不是「跟随产品」）
      clear_spec=True 退回「跟随产品级」（库里存 NULL）

    name 传空串 = 清掉显示名称（回落到 code），与 None「不动」区分。
    """
    row = conn.execute(
        "SELECT product_id, code FROM product_variants WHERE id = ?", (variant_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_VARIANT", f"型号 {variant_id} 不存在")
    product_id = int(row["product_id"])

    prod = conn.execute(
        "SELECT album_id FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    album_id = int(prod["album_id"])
    if (price_base_cents is not None or price_override_cents is not None
            or clear_price or clear_override or price_visible is not None
            or price_tiers is not None):
        require_price_edit(conn, album_id)

    sets: list[str] = []
    args: list = []

    if code is not None:
        clean = code.strip()
        if not clean:
            raise MigrateError("BAD_VARIANT_CODE", "型号不能为空")
        dup = conn.execute(
            "SELECT id FROM product_variants"
            " WHERE product_id = ? AND code = ? AND id <> ?",
            (product_id, clean, variant_id),
        ).fetchone()
        if dup:
            raise MigrateError("VARIANT_EXISTS", f"型号 {clean} 已存在",
                               f"型号 id {dup['id']}")
        sets.append("code = ?")
        args.append(clean)

    if name is not None:
        sets.append("name = ?")
        args.append(name.strip())

    if clear_price and price_base_cents is not None:
        raise MigrateError("CONFLICT", "既要清空价格又要写入价格")
    if clear_price:
        sets.append("price_base_cents = NULL")
    elif price_base_cents is not None:
        sets.append("price_base_cents = ?")
        args.append(price_base_cents)

    if clear_override:
        sets.append("price_override_cents = NULL")
    elif price_override_cents is not None:
        sets.append("price_override_cents = ?")
        args.append(price_override_cents)

    if price_visible is not None:
        sets.append("price_visible = ?")
        args.append(1 if price_visible else 0)

    if price_tiers is not None:
        tiers = normalize_price_tiers(price_tiers)
        sets.append("price_tiers_json = ?")
        args.append(json.dumps(tiers, ensure_ascii=False))
        conn.execute("DELETE FROM price_anchors WHERE owner_kind='variant' AND owner_id=? AND field LIKE 'tier_%'", (variant_id,))

    if clear_spec and spec is not None:
        raise MigrateError("CONFLICT", "既要退回跟随产品级，又要写入参数")
    if clear_spec:
        sets.append("spec_json = spec_json")
        sets.append("spec_mode = 'inherit'")
        conn.execute("DELETE FROM variant_param WHERE variant_id=?", (variant_id,))
    elif spec is not None:
        sets.append("spec_json = spec_json")
        sets.append("spec_mode = 'override'")
        _replace_params(conn, "variant_param", "variant_id", variant_id, spec)

    if not sets:
        return {"variant": _variant_dict(conn.execute(
            f"SELECT {VARIANT_COLS} FROM product_variants WHERE id = ?",
            (variant_id,)).fetchone(), conn),
            "changed": 0, "album_id": album_id, "product_id": product_id}

    ts = now or _ts()
    sets += ["dirty = 1", "updated_at = ?"]
    args += [ts, variant_id]
    conn.execute(
        f"UPDATE product_variants SET {', '.join(sets)} WHERE id = ?", args)
    currency = get_album(conn, album_id).base_currency
    if clear_price or price_base_cents is not None:
        value = None if clear_price else price_base_cents
        set_price_anchor(conn, "variant", variant_id, "price_base_cents", value, currency)
    if clear_override or price_override_cents is not None:
        value = None if clear_override else price_override_cents
        set_price_anchor(conn, "variant", variant_id, "price_override_cents", value, currency)
    if code is not None:
        next_tag = conn.execute(
            "SELECT COALESCE(MAX(sort_order),-1)+1 FROM model_tag WHERE album_id=?",
            (album_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT OR IGNORE INTO model_tag(album_id,code,sort_order,created_at) VALUES(?,?,?,?)",
            (album_id, code.strip(), int(next_tag), ts),
        )
    conn.execute("UPDATE products SET dirty = 1, updated_at = ? WHERE id = ?",
                 (ts, product_id))
    bump_revision(conn, album_id, now=ts)

    return {"variant": _variant_dict(conn.execute(
        f"SELECT {VARIANT_COLS} FROM product_variants WHERE id = ?",
            (variant_id,)).fetchone(), conn),
        "changed": 1, "album_id": album_id, "product_id": product_id}


def delete_variant(conn: sqlite3.Connection, variant_id: int, now: str = "") -> dict:
    """
    删一个型号。只剩最后一个型号时也允许删 —— 删完产品就回到「按产品报价」，
    价格字段还在，不会把产品的价格弄丢。
    """
    row = conn.execute(
        "SELECT product_id, code FROM product_variants WHERE id = ?", (variant_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_VARIANT", f"型号 {variant_id} 不存在")
    product_id = int(row["product_id"])
    prod = conn.execute(
        "SELECT album_id FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    album_id = int(prod["album_id"])

    ts = now or _ts()
    conn.execute("DELETE FROM price_anchors WHERE owner_kind='variant' AND owner_id=?", (variant_id,))
    conn.execute("DELETE FROM product_variants WHERE id = ?", (variant_id,))
    conn.execute("UPDATE products SET dirty = 1, updated_at = ? WHERE id = ?",
                 (ts, product_id))
    bump_revision(conn, album_id, now=ts)

    return {"deleted": variant_id, "code": row["code"],
            "album_id": album_id, "product_id": product_id}


def delete_product(conn: sqlite3.Connection, product_id: int, now: str = "") -> dict:
    """
    删一个产品。级联带走它的型号与图片记录（外键 ON DELETE CASCADE）。

    磁盘上的图片文件不在这里删：同一张图可能被另一个产品也引用着
    （images 按 album+stored+product 去重，物理文件只有一份），
    在这里直接删文件会让那个产品的图变成空白。
    所以只把「可能变成孤儿」的 stored 名带回给调用方，
    由它落库成功后再逐个确认没有别的引用了才删文件（见 release_files）。

    返回里带 deleted_images，让调用方知道有多少条图片记录跟着没了 ——
    用户删一个产品时应该知道「连带删了 6 张图的归属」。
    """
    row = conn.execute(
        "SELECT album_id, sku, name FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    album_id = int(row["album_id"])

    img_rows = conn.execute(
        "SELECT id, stored FROM images"
        " WHERE product_id = ?"
        "    OR variant_id IN (SELECT id FROM product_variants WHERE product_id = ?)",
        (product_id, product_id),
    ).fetchall()
    n_img = len(img_rows)

    ts = now or _ts()
    conn.execute(
        "DELETE FROM price_anchors WHERE (owner_kind='product' AND owner_id=?) "
        "OR (owner_kind='variant' AND owner_id IN (SELECT id FROM product_variants WHERE product_id=?))",
        (product_id, product_id),
    )
    conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
    bump_revision(conn, album_id, now=ts)

    return {"deleted": product_id, "sku": row["sku"], "name": row["name"],
            "deleted_images": int(n_img or 0), "album_id": album_id,
            "freed_stored": sorted({r["stored"] for r in img_rows if r["stored"]})}


def image_refs(conn: sqlite3.Connection, album_id: int, stored: str) -> int:
    """
    这张物理文件在库里还有几条引用。

    删除图片/产品之前必须问一句：同一张图可以被几个产品各挂一次
    （物理文件按 sha1 只存一份）。不看引用数就删文件，另一个产品的图
    立刻变成白框，打包时还会被算成「图片文件已丢失」而卡住整册。
    """
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE album_id = ? AND stored = ?",
        (album_id, stored),
    ).fetchone()
    return int(row["n"] or 0)



def sku_index(conn: sqlite3.Connection, album_id: int) -> dict[str, int]:
    """型号 → 产品 id。导入时按型号归位用。"""
    rows = conn.execute(
        "SELECT id, sku FROM products WHERE album_id = ? ORDER BY sort_order, id",
        (album_id,),
    ).fetchall()
    out: dict[str, int] = {}
    for r in rows:
        s = (r["sku"] or "").strip()
        if s:
            out.setdefault(s, int(r["id"]))
    return out


def update_product_prices(
    conn: sqlite3.Connection,
    product_id: int,
    price_base_cents: Optional[int] = None,
    price_override_cents: Optional[int] = None,
    price_visible: Optional[bool] = None,
    clear_override: bool = False,
    clear_base: bool = False,
    now: str = "",
) -> dict:
    """
    改一个产品的价格。会同步置脏并递增画册版本号。

    参数用 None 表示「不改这一项」，clear_override=True 才能把覆盖价清空——
    否则「不传」和「清空」无法区分，覆盖价永远删不掉。

    clear_base 是同一个道理：把录入价清空意味着「这个产品还没定价」，
    数据库里必须写成 NULL 而不是 0。写 0 的话，打包校验会认为它有价格
    （0 元也是价格），于是放过一个零元报价的产品。
    """
    require_product_price_edit(conn, product_id)
    row = conn.execute(
        "SELECT album_id FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    album_id = int(row["album_id"])

    # 既给了数值又要清空，是调用方搞混了。不要猜，直接报错。
    # 猜错的后果是价格被静默抹掉，而用户以为自己刚填了价。
    if clear_base and price_base_cents is not None:
        raise MigrateError(
            "CONFLICTING_BASE", "不能同时设置和清空录入价",
            "price_base_cents 与 clear_base 只能二选一",
        )

    ts = now or _ts()
    sets, args = ["updated_at = ?", "dirty = 1"], [ts]
    if price_base_cents is not None:
        sets.append("price_base_cents = ?")
        args.append(price_base_cents)
    if clear_base:
        sets.append("price_base_cents = NULL")
    if price_override_cents is not None:
        sets.append("price_override_cents = ?")
        args.append(price_override_cents)
    if clear_override:
        sets.append("price_override_cents = NULL")
    if price_visible is not None:
        sets.append("price_visible = ?")
        args.append(1 if price_visible else 0)

    args.append(product_id)
    conn.execute(f"UPDATE products SET {', '.join(sets)} WHERE id = ?", args)
    currency = get_album(conn, album_id).base_currency
    if price_base_cents is not None or clear_base:
        set_price_anchor(conn, "product", product_id, "price_base_cents", None if clear_base else price_base_cents, currency)
    if price_override_cents is not None or clear_override:
        set_price_anchor(conn, "product", product_id, "price_override_cents", None if clear_override else price_override_cents, currency)

    rev = bump_revision(conn, album_id, ts)
    return {"product_id": product_id, "album_id": album_id, "revision": rev}


# ---------------------------------------------------------------- 品类与批量规则

def category_index(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    """
    画册里的品类清单，带产品数与缺价数。给产品页的品类筛选芯片用。

    空品类单独归成一个「未分类」条目 —— 迁移过来的老产品 category 是空串，
    如果直接不列出来，用户会以为有几个产品凭空消失了。
    """
    rows = conn.execute(
        "SELECT COALESCE(NULLIF(TRIM(p.category), ''), '') AS cat,"
        " COUNT(*) AS n,"
        f" SUM(CASE WHEN {_pricing.UNPRICED_SQL} THEN 1 ELSE 0 END) AS unpriced"
        " FROM products p WHERE p.album_id = ?"
        " GROUP BY cat ORDER BY cat",
        (album_id,),
    ).fetchall()
    out = []
    for r in rows:
        out.append({"category": r["cat"], "count": int(r["n"] or 0),
                    "unpriced": int(r["unpriced"] or 0)})
    # 有名字的按产品数倒序排前面，未分类永远垫底 —— 它不是一个真品类
    named = [x for x in out if x["category"]]
    blank = [x for x in out if not x["category"]]
    named.sort(key=lambda x: (-x["count"], x["category"]))
    return named + blank


def preview_category_raise(
    conn: sqlite3.Connection,
    album_id: int,
    category: str,
    percent: float,
) -> dict:
    """
    预览「按品类整体调价」：只算不改。

    为什么必须有预览
    ----------------
    百分比调价是不可逆的：改完就没人知道原来的数字是多少。
    20 个产品各差几百块，用户看不出错；等客户收到报价才发现整体贵了 10%。
    所以先把「哪些产品的价格会从 A 变成 B」摆出来，再让他确认。

    没有「只调未定价」的开关
    ------------------------
    未定价恒等于 None，N × 1.1 还是 None —— 那种开关无论怎么翻都不会产生
    一个改动，是纯粹的假接口。要批量铺初始价得走「统一设价」，不是按比例调。
    """
    rows = _products_of_category(conn, album_id, category)
    items = []
    for r in rows:
        new = _raise_amount(r["price_base_cents"], percent)
        items.append({
            "product_id": int(r["id"]),
            "sku": r["sku"] or "",
            "name": r["name"] or "",
            "old_cents": r["price_base_cents"],
            "new_cents": new,
            "changed": new != r["price_base_cents"],
        })
    changed = [x for x in items if x["changed"]]
    skipped = [x for x in items if x["old_cents"] is None]
    return {
        "category": category,
        "percent": percent,
        "total": len(items),
        "changed": len(changed),
        "skipped_unpriced": len(skipped),
        "items": items,
    }


def apply_category_raise(
    conn: sqlite3.Connection,
    album_id: int,
    category: str,
    percent: float,
    now: str = "",
) -> dict:
    """
    把某个品类下所有产品的录入价整体乘以 (1 + percent/100)。

    未定价的产品跳过，不按 0 计算
    ----------------------------
    0 × 1.1 还是 0，看起来无害，但它会把「未定价」变成「定价 0 元」。
    打包校验里 0 元是一个合法价格，于是一个没填价的产品会带着 ¥0.00
    进入画册发给客户 —— 这比漏一个产品难看得多。

    事务由调用方负责。
    """
    require_price_edit(conn, album_id)
    if percent == 0:
        raise MigrateError("NO_CHANGE", "调整比例为 0，没有任何改动")

    rows = _products_of_category(conn, album_id, category)
    ts = now or _ts()
    changed = 0
    currency = get_album(conn, album_id).base_currency

    for r in rows:
        new = _raise_amount(r["price_base_cents"], percent)
        if new is None or new == r["price_base_cents"]:
            continue
        conn.execute(
            "UPDATE products SET price_base_cents = ?, dirty = 1, updated_at = ?"
            " WHERE id = ?",
            (new, ts, r["id"]),
        )
        set_price_anchor(conn, "product", int(r["id"]), "price_base_cents", new, currency)
        changed += 1

    if changed:
        bump_revision(conn, album_id, ts)

    return {
        "category": category,
        "percent": percent,
        "matched": len(rows),
        "changed": changed,
        "revision": _revision(conn, album_id),
    }


def _products_of_category(
    conn: sqlite3.Connection, album_id: int, category: str,
) -> list[sqlite3.Row]:
    """
    取某品类下的产品。category 传 '' 表示「未分类」那一组。

    品类比较用 TRIM 后精确匹配，不做模糊：'LED投光灯' 和 'LED 投光灯'
    是两个品类（导入时从文件夹名拆出来，差别是命名不一致造成的）。
    要合并得先修品类本身，不能在筛选这里悄悄合掉。
    """
    return conn.execute(
        "SELECT id, sku, name, price_base_cents FROM products"
        " WHERE album_id = ? AND COALESCE(NULLIF(TRIM(category), ''), '') = ?"
        " ORDER BY sort_order, id",
        (album_id, (category or "").strip()),
    ).fetchall()


def _raise_amount(cents: Optional[int], percent: float) -> Optional[int]:
    """
    单个金额按百分比上调。未定价保持未定价 —— 理由见 apply_category_raise。

    用 Decimal + ROUND_HALF_UP，与 _migrate_amount 一致：先用 float 乘再 round，
    19.99 × 1.15 这类会掉一分钱，一千个产品就是十块钱的误差。
    """
    if cents is None:
        return None
    factor = Decimal(1) + Decimal(str(percent)) / Decimal(100)
    return int((Decimal(cents) * factor).quantize(Decimal("1"),
                                                  rounding=ROUND_HALF_UP))


def _revision(conn: sqlite3.Connection, album_id: int) -> int:
    row = conn.execute("SELECT revision FROM albums WHERE id = ?",
                       (album_id,)).fetchone()
    return int(row["revision"]) if row else 0


# ---------------------------------------------------------------- 品类回填

def preview_category_backfill(conn: sqlite3.Connection, album_id: int) -> dict:
    """
    从产品名里拆品类，回填那些品类还空着的产品。只算不改。

    为什么只填空白、不覆盖
    ----------------------
    已有品类的产品可能是人工录进去的、或者按某种内部口径写过的
    （比如把「LED投光灯」写成「投光灯系列」）。自动拆名只是猜测，
    猜出来的东西没有资格覆盖人已经确认过的值。

    为什么不能把「拆不出」当失败
    ----------------------------
    '老产品'、'产品3'、'杂图' 这类名字里没有型号，拆不出品类。
    这是数据本身的问题，不是程序错误 —— 报错会让整批回填卡在一个
    本来就该人工处理的产品上。所以跳过它，在结果里列出来让用户知道。
    """
    from .image_match import split_folder_name

    rows = conn.execute(
        "SELECT id, sku, name, category FROM products"
        " WHERE album_id = ? ORDER BY sort_order, id",
        (album_id,),
    ).fetchall()

    items, skipped_blank, skipped_has_cat = [], [], []
    # 回填后的品类分布。直接在这一轮算完，不再回头扫 rows ——
    # 边写边查的写法既慢又容易在空值处理上出错。
    after: dict[str, int] = {}

    for r in rows:
        cur_cat = (r["category"] or "").strip()
        if cur_cat:
            after[cur_cat] = after.get(cur_cat, 0) + 1
            skipped_has_cat.append({"product_id": int(r["id"]), "sku": r["sku"] or "",
                                    "name": r["name"] or "", "category": cur_cat})
            continue

        cat, _ = split_folder_name(r["name"] or "")
        if not cat:
            after[""] = after.get("", 0) + 1     # 拆不出，仍留在未分类
            skipped_blank.append({"product_id": int(r["id"]), "sku": r["sku"] or "",
                                  "name": r["name"] or ""})
            continue

        after[cat] = after.get(cat, 0) + 1
        item = {"product_id": int(r["id"]), "sku": r["sku"] or "",
                "name": r["name"] or "", "category": cat}
        items.append(item)

    return {
        "total": len(rows),
        "filled": len(items),
        "skipped_blank": len(skipped_blank),
        "skipped_has_cat": len(skipped_has_cat),
        "items": items,
        "cannot_infer": skipped_blank,
        "categories_after": [{"category": k, "count": v}
                             for k, v in sorted(after.items(),
                                                key=lambda x: (not x[0], -x[1], x[0]))],
    }


def apply_category_backfill(
    conn: sqlite3.Connection, album_id: int, now: str = "",
) -> dict:
    """
    执行回填。只写品类为空的那些产品，已有品类一律不碰。

    回填不算「产出内容变化」：品类只影响库内分组与筛选，
    不进分享包的版面，也不改任何金额。所以这里不 bump_revision、
    也不置 dirty —— 置脏会让整册变成「未打包」，用户被迫重新打包一次
    才能发给客户，而他其实一个像素都没改。

    事务由调用方负责。
    """
    from .image_match import split_folder_name

    rows = conn.execute(
        "SELECT id, name FROM products"
        " WHERE album_id = ? AND COALESCE(NULLIF(TRIM(category), ''), '') = ''",
        (album_id,),
    ).fetchall()

    ts = now or _ts()
    changed = 0
    for r in rows:
        cat, _ = split_folder_name(r["name"] or "")
        if not cat:
            continue
        conn.execute(
            "UPDATE products SET category = ?, updated_at = ? WHERE id = ?",
            (cat, ts, r["id"]),
        )
        changed += 1

    return {"filled": changed, "revision": _revision(conn, album_id)}


# ---------------------------------------------------------------- 图片

def add_image(
    conn: sqlite3.Connection,
    album_id: int,
    product_id: Optional[int],
    filename: str,
    stored: str,
    ext: str = ".jpg",
    width: int = 0,
    height: int = 0,
    bytes_: int = 0,
    guess: str = "",
    sort_order: Optional[int] = None,
    variant_id: Optional[int] = None,
    now: str = "",
) -> Optional[int]:
    """
    收一张图。返回新 id；同一张图（同 album + 同 stored）已存在时返回 None。

    用 INSERT OR IGNORE + 唯一索引而不是先查再插：批量导入几千张时，
    「查一次插一次」是两倍往返，而且两个并发导入会同时查到不存在再一起插。

    variant_id 有值 = 这张图只挂在该型号下。产品级封面仍然取第一张
    variant_id 为空的图，所以型号图不会把产品卡片顶掉。
    """
    ts = now or _ts()
    if sort_order is None:
        sort_order = next_sort_order(conn, album_id, product_id, variant_id)
    cur = conn.execute(
        "INSERT OR IGNORE INTO images"
        " (album_id, product_id, variant_id, filename, stored, ext, width, height,"
        "  bytes, guess, sort_order, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (album_id, product_id, variant_id, filename, stored, ext, width, height,
         bytes_, guess, sort_order, ts),
    )
    if cur.rowcount == 0:
        return None
    return int(cur.lastrowid)


def next_sort_order(
    conn: sqlite3.Connection,
    album_id: int,
    product_id: Optional[int],
    variant_id: Optional[int] = None,
) -> int:
    """
    同一归属内的顺序号，接在最大号后面。

    归属分三种，彼此独立：
      产品级（product 有值、variant 空）→ 产品卡片与封面的图
      型号级（variant 有值）           → 只在这个型号下出现
      待认领（product 空）             → 导入后还没归位
    产品级的排序不能被型号图顶起来，否则型号图插进来会把封面挤到第二张。
    """
    if variant_id is not None:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS n FROM images"
            " WHERE album_id = ? AND variant_id = ?",
            (album_id, variant_id),
        ).fetchone()
    elif product_id is None:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS n FROM images"
            " WHERE album_id = ? AND product_id IS NULL",
            (album_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS n FROM images"
            " WHERE album_id = ? AND product_id = ? AND variant_id IS NULL",
            (album_id, product_id),
        ).fetchone()
    return int(row["n"]) + 1


IMG_COLS = ("id, album_id, product_id, variant_id, filename, stored, ext,"
            " width, height, bytes, guess, sort_order")


def list_images(
    conn: sqlite3.Connection,
    album_id: int,
    product_id: Optional[int] = None,
    unclaimed: bool = False,
    variant_id: Optional[int] = None,
    variant_only: bool = False,
) -> list[dict]:
    """
    按归属列图。

    默认（只给 product_id）返回该产品的**产品级**图，不含型号图 ——
    产品卡片和封面用的是这一组，型号图混进来会让封面变成某个接口的照片。

    要型号图就显式给 variant_id；variant_only=True 则只取该产品的型号图，
    用于「这个产品下所有型号的图一共多少张」这类统计。
    """
    if unclaimed:
        rows = conn.execute(
            f"SELECT {IMG_COLS} FROM images"
            " WHERE album_id = ? AND product_id IS NULL"
            " ORDER BY filename",
            (album_id,),
        ).fetchall()
    elif variant_id is not None:
        rows = conn.execute(
            f"SELECT {IMG_COLS} FROM images"
            " WHERE album_id = ? AND variant_id = ?"
            " ORDER BY sort_order, id",
            (album_id, variant_id),
        ).fetchall()
    elif variant_only:
        rows = conn.execute(
            f"SELECT {IMG_COLS} FROM images"
            " WHERE album_id = ? AND product_id = ? AND variant_id IS NOT NULL"
            " ORDER BY variant_id, sort_order, id",
            (album_id, product_id),
        ).fetchall()
    elif product_id is None:
        rows = conn.execute(
            f"SELECT {IMG_COLS} FROM images WHERE album_id = ?"
            " ORDER BY product_id, sort_order, id",
            (album_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT {IMG_COLS} FROM images"
            " WHERE album_id = ? AND product_id = ? AND variant_id IS NULL"
            " ORDER BY sort_order, id",
            (album_id, product_id),
        ).fetchall()
    return [dict(r) for r in rows]


def image_map(conn: sqlite3.Connection, album_id: int) -> dict[int, list[dict]]:
    """
    一次把所有**产品级**图按产品分好组。产品页要一次性画完左栏缩略图，
    逐产品查会变成 N+1（12 个产品也要 13 次查询，几百个更明显）。

    型号图不进这个表：它的归属是型号不是产品，混进来会让产品卡片
    显示成某个接口的照片。型号图走 variant_image_map。
    """
    rows = conn.execute(
        f"SELECT {IMG_COLS} FROM images"
        " WHERE album_id = ? AND product_id IS NOT NULL AND variant_id IS NULL"
        " ORDER BY product_id, sort_order, id",
        (album_id,),
    ).fetchall()
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(int(r["product_id"]), []).append(dict(r))
    return out


def variant_image_map(conn: sqlite3.Connection, album_id: int) -> dict[int, list[dict]]:
    """
    整册的型号图，按 variant_id 分组。理由同 image_map：一次查完，不做 N+1。
    """
    rows = conn.execute(
        f"SELECT {IMG_COLS} FROM images"
        " WHERE album_id = ? AND variant_id IS NOT NULL"
        " ORDER BY variant_id, sort_order, id",
        (album_id,),
    ).fetchall()
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(int(r["variant_id"]), []).append(dict(r))
    return out


def image_by_id(conn: sqlite3.Connection, image_id: int) -> Optional[dict]:
    row = conn.execute(
        f"SELECT {IMG_COLS} FROM images WHERE id = ?", (image_id,)
    ).fetchone()
    return dict(row) if row else None


def claim_image(
    conn: sqlite3.Connection,
    image_id: int,
    product_id: Optional[int],
    variant_id: Optional[int] = None,
) -> dict:
    """
    改归属。product_id=None 表示退回「待认领」。

    必须校验产品与图片同属一本画册 —— 否则前端传错一个 id，
    图片就跑到别人的画册里去了，而且翻遍产品页都找不到它。

    variant_id 有值 = 挂到该型号下。此时 product_id 会被强制改成
    该型号所属的产品：型号归属本身就蕴含了产品归属，允许两者不一致
    会出现「图挂在 A 产品的 B 型号下，但 product_id 写的是 C」这种
    查不出来的坏数据。
    """
    img = image_by_id(conn, image_id)
    if img is None:
        raise MigrateError("NO_IMAGE", f"图片 {image_id} 不存在")

    if variant_id is not None:
        vrow = conn.execute(
            "SELECT product_id FROM product_variants WHERE id = ?", (variant_id,)
        ).fetchone()
        if vrow is None:
            raise MigrateError("NO_VARIANT", f"型号 {variant_id} 不存在")
        owner = int(vrow["product_id"])
        if product_id is not None and int(product_id) != owner:
            raise MigrateError(
                "CROSS_PRODUCT", "型号不属于该产品",
                f"型号 {variant_id} 属于产品 {owner}",
            )
        product_id = owner

    if product_id is not None:
        row = conn.execute(
            "SELECT album_id FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if row is None:
            raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
        if int(row["album_id"]) != int(img["album_id"]):
            raise MigrateError(
                "CROSS_ALBUM", "图片与目标产品不属于同一本画册",
                "请确认当前画册是否正确",
            )

    order = next_sort_order(conn, img["album_id"], product_id, variant_id)
    conn.execute(
        "UPDATE images SET product_id = ?, variant_id = ?, sort_order = ?"
        " WHERE id = ?",
        (product_id, variant_id, order, image_id),
    )
    return {
        "image_id": image_id,
        "album_id": int(img["album_id"]),
        "from_product_id": img["product_id"],
        "to_product_id": product_id,
        "from_variant_id": img["variant_id"],
        "to_variant_id": variant_id,
    }


def delete_image(conn: sqlite3.Connection, image_id: int) -> dict:
    img = image_by_id(conn, image_id)
    if img is None:
        raise MigrateError("NO_IMAGE", f"图片 {image_id} 不存在")
    conn.execute("DELETE FROM images WHERE id = ?", (image_id,))
    return {
        "image_id": image_id,
        "album_id": int(img["album_id"]),
        "product_id": img["product_id"],
        "variant_id": img["variant_id"],
        "stored": img["stored"],
    }


def image_stats(conn: sqlite3.Connection, album_id: int) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN product_id IS NULL THEN 1 ELSE 0 END) AS unclaimed,"
        " COALESCE(SUM(bytes), 0) AS bytes"
        " FROM images WHERE album_id = ?",
        (album_id,),
    ).fetchone()
    total = int(row["total"] or 0)
    unclaimed = int(row["unclaimed"] or 0)
    return {
        "total": total,
        "linked": total - unclaimed,
        "unclaimed": unclaimed,
        "bytes": int(row["bytes"] or 0),
    }


def products_with_images(conn: sqlite3.Connection, album_id: int) -> set[int]:
    rows = conn.execute(
        "SELECT DISTINCT product_id FROM images"
        " WHERE album_id = ? AND product_id IS NOT NULL",
        (album_id,),
    ).fetchall()
    return {int(r["product_id"]) for r in rows}


def touch_images(
    conn: sqlite3.Connection, album_id: int, product_ids: Iterable[Optional[int]]
) -> int:
    """
    图片变了：相关产品置脏，画册版本号 +1。

    不置脏的后果比改价更隐蔽 —— 价格没变、界面显示「已打包」，
    但包里少了三张图，用户会照旧把旧包发出去。
    """
    pids = {int(p) for p in product_ids if p is not None}
    if not pids:
        # 只有待认领的图进来时不动版本号：那些图还没归属任何产品，
        # 打包产物一个字节都不会变。加了版本号会让用户看到「有未打包变更」，
        # 点进去却什么都没改。
        row = conn.execute(
            "SELECT revision FROM albums WHERE id = ?", (album_id,)
        ).fetchone()
        return int(row["revision"]) if row else 0
    for pid in pids:
        conn.execute("UPDATE products SET dirty = 1 WHERE id = ?", (pid,))
    return bump_revision(conn, album_id)


# ---------------------------------------------------------------- 改币种

MIGRATE_MODES = ("keep", "convert", "clear")


def change_currency(
    conn: sqlite3.Connection,
    album_id: int,
    to_currency: str,
    mode: str,
    rate_from: Optional[float] = None,
    rate_to: Optional[float] = None,
    rate_field: str = "",
    now: str = "",
) -> dict:
    """
    把画册的录入币种改成 to_currency，并按 mode 处理存量价格。

    参数
    ----
    mode = 'keep'     数字不动，只换符号。危险，但用户明确选择时允许。
    mode = 'convert'  按牌价换算；有人民币锚值时以其为准，避免往返舍入。
    mode = 'clear'    全部置为未定价。

    rate_from / rate_to 都是「中行原始牌价」（人民币 / 100 外币）：
        rate_from  旧币种对人民币的牌价；只有缺少人民币锚值时才需要
        rate_to    新币种对人民币的牌价，to_currency   == CNY 时不需要
    之所以要两个，是因为 USD→EUR 这类交叉换算必须经人民币中转，
    只给一个汇率算不出来。这与前端 project() 的两段式算法一致。

    返回摘要 dict，供接口直接回给前端或写日志。

    事务语义
    --------
    整个函数调用方必须包在 transaction() 里。本函数内部不 commit，
    出错直接抛 MigrateError 让外层 ROLLBACK。
    """
    require_price_edit(conn, album_id)
    if mode not in MIGRATE_MODES:
        raise MigrateError("BAD_MODE", f"未知的迁移方式：{mode!r}")

    to_currency = (to_currency or "").upper()
    if not to_currency or len(to_currency) != 3:
        raise MigrateError("BAD_CURRENCY", f"币种代码不合法：{to_currency!r}")

    album = get_album(conn, album_id)
    from_currency = album.base_currency

    if to_currency == from_currency:
        raise MigrateError("SAME_CURRENCY", "新币种与当前币种相同，无需修改")

    # convert 必须有汇率。缺汇率宁可整体失败，也不做部分换算——
    # 部分换算会让一部分产品保真、一部分失真，且事后无法分辨哪些是哪种。
    if mode == "convert":
        if to_currency != "CNY" and (rate_to is None or rate_to <= 0):
            raise MigrateError(
                "NO_RATE",
                f"缺少 {to_currency} 对人民币的汇率，无法换算",
                "请先到汇率页同步牌价，或改用「数字保留」「清空重录」",
            )

    rows = conn.execute(
        "SELECT id, price_base_cents, price_override_cents,lump_price_cents,lump_min_cents,lump_max_cents"
        " FROM products WHERE album_id = ?",
        (album_id,),
    ).fetchall()

    # 型号价格必须一起迁移。
    # 有型号的产品，对外报价取的是型号价，产品级价格根本不参与计算 ——
    # 只换产品价会得到「币种显示 USD、型号数字还是人民币」的册子，
    # 而且界面上一分钱都看不出异常，客户按 7 倍价差下单。
    vrows = conn.execute(
        "SELECT v.id, v.product_id, v.price_base_cents, v.price_override_cents, v.price_tiers_json"
        " FROM product_variants v JOIN products p ON p.id = v.product_id"
        " WHERE p.album_id = ?",
        (album_id,),
    ).fetchall()

    ts = now or _ts()
    affected_ids: set[int] = set()
    cleared = 0

    def migrate_price(owner_kind: str, owner_id: int, field: str, amount: int | None) -> int | None:
        if mode != "convert":
            migrated = _migrate_amount(amount, from_currency, to_currency, mode, rate_from, rate_to)
            if mode == "clear" or to_currency != "CNY":
                _put_price_anchor(conn, album_id, owner_kind, owner_id, field, None)
            else:
                _put_price_anchor(conn, album_id, owner_kind, owner_id, field, migrated)
            return migrated
        if amount is None:
            _put_price_anchor(conn, album_id, owner_kind, owner_id, field, None)
            return None
        anchor = conn.execute(
            "SELECT cny_cents FROM price_anchors WHERE owner_kind=? AND owner_id=? AND field=?",
            (owner_kind, owner_id, field),
        ).fetchone()
        if anchor is not None:
            cny_cents = int(anchor["cny_cents"])
        elif from_currency == "CNY":
            cny_cents = int(amount)
        else:
            cny_cents = _migrate_amount(amount, from_currency, "CNY", "convert", rate_from, None)
        _put_price_anchor(conn, album_id, owner_kind, owner_id, field, cny_cents)
        if to_currency == "CNY":
            return cny_cents
        return _migrate_amount(cny_cents, "CNY", to_currency, "convert", None, rate_to)

    for r in rows:
        for field in ("lump_price_cents", "lump_min_cents", "lump_max_cents"):
            amount = migrate_price("product", int(r["id"]), field, r[field])
            if amount != r[field]:
                affected_ids.add(int(r["id"]))
            conn.execute(f"UPDATE products SET {field}=? WHERE id=?", (amount, r["id"]))
        new_base = migrate_price("product", int(r["id"]), "price_base_cents", r["price_base_cents"])
        new_ovr = migrate_price("product", int(r["id"]), "price_override_cents", r["price_override_cents"])

        if new_base != r["price_base_cents"] or new_ovr != r["price_override_cents"]:
            affected_ids.add(int(r["id"]))
        if r["price_base_cents"] is not None and new_base is None:
            cleared += 1

        # 价格变了就置脏。keep 模式下数字没变但币种符号变了，
        # 产出内容同样变了，所以整册一律置脏。
        conn.execute(
            "UPDATE products SET price_base_cents = ?, price_override_cents = ?,"
            " dirty = 1, updated_at = ? WHERE id = ?",
            (new_base, new_ovr, ts, r["id"]),
        )

    for v in vrows:
        tiers = normalize_price_tiers(v["price_tiers_json"])
        if mode == "clear":
            tiers = []
            conn.execute("DELETE FROM price_anchors WHERE owner_kind='variant' AND owner_id=? AND field LIKE 'tier_%'", (v["id"],))
        else:
            for idx, tier in enumerate(tiers):
                tier["price_cents"] = migrate_price("variant", int(v["id"]), f"tier_{idx}", tier["price_cents"])
        conn.execute("UPDATE product_variants SET price_tiers_json=? WHERE id=?", (json.dumps(tiers), v["id"]))
        new_base = migrate_price("variant", int(v["id"]), "price_base_cents", v["price_base_cents"])
        new_ovr = migrate_price("variant", int(v["id"]), "price_override_cents", v["price_override_cents"])
        if new_base != v["price_base_cents"] or new_ovr != v["price_override_cents"]:
            affected_ids.add(int(v["product_id"]))
        if v["price_base_cents"] is not None and new_base is None:
            cleared += 1
        conn.execute(
            "UPDATE product_variants SET price_base_cents = ?,"
            " price_override_cents = ?, dirty = 1, updated_at = ? WHERE id = ?",
            (new_base, new_ovr, ts, v["id"]),
        )

    affected = len(affected_ids)

    conn.execute(
        "UPDATE albums SET base_currency = ?, revision = revision + 1,"
        " updated_at = ? WHERE id = ?",
        (to_currency, ts, album_id),
    )

    conn.execute(
        "INSERT INTO currency_changes"
        " (album_id, from_currency, to_currency, mode, affected, cleared,"
        "  rate_field, rate_value, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            album_id, from_currency, to_currency, mode, affected, cleared,
            rate_field or None, rate_to if mode == "convert" else None, "", ts,
        ),
    )

    return {
        "album_id": album_id,
        "from_currency": from_currency,
        "to_currency": to_currency,
        "mode": mode,
        "affected": affected,
        "cleared": cleared,
        "rate_from": rate_from if mode == "convert" else None,
        "rate_to": rate_to if mode == "convert" else None,
        "rate_field": rate_field or None,
        "total_products": len(rows),
        "unpriced_after": unpriced_count(conn, album_id),
    }


def _migrate_amount(
    cents: Optional[int],
    from_cur: str,
    to_cur: str,
    mode: str,
    rate_from: Optional[float],
    rate_to: Optional[float],
) -> Optional[int]:
    """
    单个金额的迁移。未定价（None）保持 None，绝不变成 0。

    换算一律走「旧币种 → 人民币 → 新币种」两段式，
    与前端 project() 完全一致。交叉换算（USD→EUR）靠这个才对。
    """
    if cents is None:
        return None
    if mode == "clear":
        return None
    if mode == "keep":
        return cents

    value = Decimal(cents) / Decimal(100)          # 分 → 元

    # 第一段：旧币种 → 人民币
    if from_cur == "CNY":
        cny = value
    else:
        # 不用 assert 校验：python -O 会把 assert 全部剥离，
        # 生产环境一旦加了优化参数，这里就会静默算出错误金额。
        if rate_from is None or rate_from <= 0:
            raise MigrateError("NO_RATE", f"缺少 {from_cur} 的汇率，无法换算")
        cny = value * (Decimal(str(rate_from)) / Decimal(100))

    # 第二段：人民币 → 新币种
    if to_cur == "CNY":
        out = cny
    else:
        if rate_to is None or rate_to <= 0:
            raise MigrateError("NO_RATE", f"缺少 {to_cur} 的汇率，无法换算")
        out = cny / (Decimal(str(rate_to)) / Decimal(100))

    return int((out * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def list_currency_changes(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM currency_changes WHERE album_id = ? ORDER BY id DESC",
        (album_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _ts() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 选购单
#
# 一张单 = 一次询价的定格：客户、备注、若干「产品 + 型号 + 数量 + 单价」。
# 单价存快照（加入那一刻的对外价），当前价另外算出来做对比 —— 见 SCHEMA 里
# selection_items 处的说明。任何写操作都刷新 updated_at，列表页按它排序。

#: 选购单明细的统一查询：把产品名、型号名、当前价一次带出来。
#: 不做 N+1：一份清单几十行，逐行再查产品与型号是几十次往返。
_SELECTION_ITEM_SQL = """
SELECT si.id, si.order_id, si.product_id, si.variant_id, si.qty, si.unit, si.pricing_mode,
       si.unit_price_cents, si.discount_percent, si.unit_reduction_cents, si.tier_snapshot_json,
       si.sort_order, si.binding_group_id,
       p.name  AS product_name, p.sku AS product_sku,
       p.album_id AS product_album_id, pa.name AS product_album_name,
       pa.base_currency AS product_currency, pa.rule_percent AS product_rule,
       p.price_base_cents AS p_base, p.price_override_cents AS p_override,
       p.price_visible AS p_visible,
       v.code  AS variant_code, v.name AS variant_name, v.price_tiers_json AS v_tiers_json,
       v.price_base_cents AS v_base, v.price_override_cents AS v_override,
       v.price_visible AS v_visible
  FROM selection_items si
  JOIN products p ON p.id = si.product_id
  JOIN albums pa ON pa.id = p.album_id
  LEFT JOIN product_variants v ON v.id = si.variant_id
"""


def create_selection(
    conn: sqlite3.Connection,
    album_id: int,
    title: str = "",
    customer: str = "",
    note: str = "",
    now: str = "",
    profile_id: Optional[int] = None,
) -> int:
    """
    新建一张选购单。标题留空时用「选购单 + 日期」，避免列表里一排同名。

    profile_id 不传就留 NULL = 跟随默认身份。不在建单时把默认身份的 id
    拷进来：用户之后改默认身份，新单子应当自动换人，
    而「建单时定格」会让他在设置里怎么改都不生效。
    """
    album = get_album(conn, album_id)          # 不存在 → NO_ALBUM
    ts = now or _ts()
    clean = (title or "").strip()
    if not clean:
        clean = f"{album.name} 选购单 {ts[5:10]}"
    if profile_id is not None:
        get_profile(conn, profile_id)          # 不存在 → NO_PROFILE
    cur = conn.execute(
        "INSERT INTO selection_orders"
        " (album_id, title, customer, note, currency, profile_id,"
        "  created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (album_id, clean, (customer or "").strip(), (note or "").strip(),
         album.base_currency, int(profile_id) if profile_id else None, ts, ts),
    )
    sid = int(cur.lastrowid)
    profile = get_profile(conn, profile_id) if profile_id else default_profile(conn)
    conn.execute("UPDATE selection_orders SET stamp_data=? WHERE id=?", ((profile or {}).get("stamp_data", ""), sid))
    conn.execute("UPDATE selection_orders SET order_date=? WHERE id=?", (datetime.now().strftime("%Y-%m-%d"), sid))
    return sid


def selection_no(selection_id: int) -> str:
    """
    选购单的对外单号。**全系统唯一的拼接处。**

    为什么要有这个函数
    ------------------
    单号不是库里的列，是 `S + 补零到 4 位` 的 id。之前只在 quote.py 里
    内联写成 `f"S{order['id']:04d}"`，于是别的地方都自己猜 ——
    card.py / card_api.py / sheet.py 一律去读 `order["no"]`，
    而 selection_orders 表**没有 no 这一列**，`dict.get` 拿到 None，
    `.strip()` 之后是空串：
      - 分享 HTML 正常显示 S0001（那里没走这条错路）；
      - 长图副标题变成「报价清单 · ACME」，单号没了；
      - Excel 的 `PI No.` 整行被「值为空就跳过」的逻辑吞掉 ——
        客户拿到 PI 却不知道单号，回信只能描述「那张前照灯的」。
    三处口径不一致，根因是同一个格式被抄了三遍还抄错了键名。

    改成一函数之后，任何地方要单号都调这里；将来要改成
    「YOBIS-2026-0001」这种带年份/前缀的正式编号，也只改这一处。
    """
    try:
        return f"S{int(selection_id):04d}"
    except (TypeError, ValueError):
        return ""


def get_selection_row(conn: sqlite3.Connection, selection_id: int) -> dict:
    row = conn.execute(
        "SELECT * FROM selection_orders WHERE id = ?", (selection_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_SELECTION", f"选购单 {selection_id} 不存在")
    return dict(row)


def list_selections(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    """
    画册下的全部选购单，带行数与合计金额。

    金额分两段算：SQL 只负责把明细压成三个整数（折扣前小计、折扣后小计、
    件数），整单减免/运费/税/定金交给 selection_money.totals_from_sums。
    这样列表页不用为每张单把明细读出来循环，公式又和详情页、报价单
    共用同一份 —— 之前两处各算一遍，加了折扣之后必然出现
    「列表 ¥3,480、点进去 ¥3,410」。

    total_cents 保证等于详情页的 total_cents（含全部整单参数），
    列表上的「¥X」和点进去看到的一致。
    """
    rows = conn.execute(
        f"""
        SELECT o.*,
               COUNT(i.id) AS item_count,
               COALESCE(SUM({_money.LINE_GROSS_SQL}), 0) AS gross_cents,
               COALESCE(SUM({_money.LINE_SUBTOTAL_SQL}), 0) AS subtotal_cents,
               COALESCE(SUM(i.qty), 0) AS qty_total
          FROM selection_orders o
          LEFT JOIN selection_items i ON i.order_id = o.id
         WHERE o.album_id = ?
         GROUP BY o.id
         ORDER BY o.updated_at DESC, o.id DESC
        """,
        (album_id,),
    ).fetchall()

    out: list[dict] = []
    for r in rows:
        d = dict(r)
        inst = _installments_of(d)
        tot = _money.totals_from_sums(
            d.pop("gross_cents"), d.pop("subtotal_cents"), d.pop("qty_total"),
            discount_cents=d.get("discount_cents") or 0,
            freight_cents=d.get("freight_cents") or 0,
            tax_percent=d.get("tax_percent") or 0,
            tax_included=bool(d.get("tax_included")),
            deposit_percent=d.get("deposit_percent") or 0,
            installment_percents=[x["percent"] for x in inst],
            installment_labels=[x["label"] for x in inst],
        )
        # 只把列表真正会读的几个键摊平到顶层，其余整包挂在 totals 下：
        # 列表页要排序、要显示「已优惠」，不需要 15 个中间量挤在同一层。
        d["total_cents"] = tot["total_cents"]
        d["qty_total"] = tot["qty_total"]
        d["totals"] = tot
        out.append(d)
    return out


def _installments_of(order: dict) -> list[dict]:
    """
    把 installments_json 解成 [{"label": str, "percent": float}]。

    坏 JSON 一律当「不分期」处理而不是抛错：这一列由老库补列而来，
    用户的库可能被外部工具改过。报价单少了分期信息仍然能发出去，
    而 500 会让整张单打不开 —— 两害相权取轻。
    """
    raw = order.get("installments_json")
    if not raw:
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    for it in data:
        if not isinstance(it, dict):
            continue
        try:
            pct = float(it.get("percent") or 0)
        except (TypeError, ValueError):
            continue
        out.append({"label": str(it.get("label") or ""), "percent": pct})
        if len(out) >= _money.MAX_INSTALLMENTS:
            break
    return out


def _clean_installments(items: list[dict]) -> list[dict]:
    """
    写入前的清洗。只留 label/percent 两个字段，并丢掉 0% 的期。

    范围校验在这里做（0–100）而不是交给 Pydantic：手机端与脚本
    直连 db 时没有 schema 兜底，写进一个 900% 的分期会让报价单
    显示一排荒谬的数字。
    """
    out: list[dict] = []
    for it in (items or []):
        if not isinstance(it, dict):
            raise MigrateError("BAD_INSTALLMENT", "分期项必须是对象")
        try:
            pct = float(it.get("percent") or 0)
        except (TypeError, ValueError):
            raise MigrateError("BAD_INSTALLMENT", "分期比例不是数字",
                               f"收到 {it.get('percent')!r}")
        if pct < 0 or pct > 100:
            raise MigrateError("BAD_INSTALLMENT",
                               "每期比例必须在 0–100 之间", f"收到 {pct}")
        if pct == 0:
            continue                      # 0% 的一期在单据上只是噪音
        out.append({"label": str(it.get("label") or "").strip()[:24],
                    "percent": round(pct, 4)})
        if len(out) >= _money.MAX_INSTALLMENTS:
            break
    return out


def update_selection(
    conn: sqlite3.Connection,
    selection_id: int,
    title: Optional[str] = None,
    customer: Optional[str] = None,
    note: Optional[str] = None,
    profile_id: Optional[int] = None,
    clear_profile: bool = False,
    now: str = "",
    currency: Optional[str] = None,
    discount_cents: Optional[int] = None,
    freight_cents: Optional[int] = None,
    tax_percent: Optional[float] = None,
    tax_included: Optional[bool] = None,
    deposit_percent: Optional[float] = None,
    installments: Optional[list[dict]] = None,
    order_no: str | None = None,
    order_date: str | None = None,
    language: str | None = None,
    customer_info: dict | None = None,
    fx_rate: float | None = None,
    clauses: list[str] | None = None,
    refresh_stamp: bool = False,
) -> dict:
    """
    改标题 / 客户 / 备注 / 出具身份 / 币种 / 整单金额参数。
    None = 不动；空串是合法的「清掉」。

    profile_id 与 clear_profile 分成两个参数，而不是「传 0 表示清空」：
    0 不是合法主键，用它当哨兵会让「id 为 0 的身份」变成不可表达的状态，
    而这个约定没有任何地方能强制住 —— 迟早有人传 None 想清空，
    发现清不掉，然后加一个 `or 0`。两个具名参数把意图写在签名上。

    金额参数同样用 None 表示「不动」：0 是合法值（取消减免、取消税），
    所以不能拿 0 当哨兵。校验都在写入前做完 —— 半截 UPDATE 比报错更难查。
    """
    order = get_selection_row(conn, selection_id)
    if clauses is not None and (not isinstance(clauses, list) or any(not isinstance(v, str) for v in clauses)):
        raise MigrateError("BAD_CLAUSES", "自由条款必须为文本条目")
    sets: list[str] = []
    args: list = []
    for col, val in (("title", title), ("customer", customer),
                     ("note", note), ("order_no", order_no), ("order_date", order_date),
                     ("language", language)):
        if val is None:
            continue
        sets.append(f"{col} = ?")
        args.append(val.strip())

    if order_date is not None and order_date:
        try:
            datetime.strptime(order_date, "%Y-%m-%d")
        except ValueError as exc:
            raise MigrateError("BAD_DATE", "日期格式应为 YYYY-MM-DD") from exc
    if language is not None and language not in ("zh-Hans", "en", "ru", "es", "pt", "ar"):
        raise MigrateError("BAD_LANGUAGE", "不支持的语言")
    if customer_info is not None:
        allowed = {"company", "address", "phone", "email", "trade_terms", "payment_terms", "bank_info"}
        if set(customer_info) - allowed or any(not isinstance(v, str) or len(v) > 2000 for v in customer_info.values()):
            raise MigrateError("BAD_CUSTOMER_INFO", "客户资料字段无效或过长")
        sets.append("customer_info_json = ?")
        args.append(json.dumps({k: v.strip() for k, v in customer_info.items()}, ensure_ascii=False))

    if clauses is not None:
        sets.append("clauses_json = ?")
        args.append(json.dumps(clauses, ensure_ascii=False))
    if refresh_stamp or profile_id is not None or clear_profile:
        chosen = profile_id if profile_id is not None else (None if clear_profile else order.get("profile_id"))
        profile = get_profile(conn, chosen) if chosen else default_profile(conn)
        sets.append("stamp_data = ?")
        args.append((profile or {}).get("stamp_data", ""))

    # ---- 整单金额参数 ----
    if discount_cents is not None:
        v = int(discount_cents)
        if v < 0:
            raise MigrateError("BAD_DISCOUNT", "整单减免不能为负数",
                               "要给折扣请用行折扣或改单价")
        sets.append("discount_cents = ?")
        args.append(v)
        sets.extend(["source_discount_cents = ?", "source_discount_currency = ?"])
        args.extend([v, (currency or order["currency"]).upper()])
    if freight_cents is not None:
        v = int(freight_cents)
        if v < 0:
            raise MigrateError("BAD_FREIGHT", "运费不能为负数")
        sets.append("freight_cents = ?")
        args.append(v)
        sets.extend(["source_freight_cents = ?", "source_freight_currency = ?"])
        args.extend([v, (currency or order["currency"]).upper()])
    for col, val, code, label in (
        ("tax_percent", tax_percent, "BAD_TAX", "税率"),
        ("deposit_percent", deposit_percent, "BAD_DEPOSIT", "定金比例"),
    ):
        if val is None:
            continue
        v = float(val)
        if v < 0 or v > 100:
            raise MigrateError(code, f"{label}必须在 0–100 之间", f"收到 {v}")
        sets.append(f"{col} = ?")
        args.append(v)
    if tax_included is not None:
        sets.append("tax_included = ?")
        args.append(1 if tax_included else 0)

    # ---- 分期表 ----
    # 传列表 = 设定分期，传空列表 = 明确「取消分期」，传 None = 不动。
    # 三者必须分开：用户点了「清除分期」传 []，如果被当成「没传」，
    # 分期表会一直挂在那里删不掉。
    #
    # 「定金」与「分期」的关系要小心处理，它们是同一件事的两个粒度，
    # 但**不是**同一个字段的两种写法：
    #   - 只填定金比例、不分期  → installment_percents=[] + deposit_percent=30
    #   - 填了分期              → 以分期为准，定金 = 第一期
    # 前端每次保存都会带上 installments（可能是 []），所以这里不能
    # 一看到 installments 是空列表就把 deposit_percent 归零 ——
    # 那会把用户刚填的 30% 定金静默清掉（界面显示 300.00、库里却是 0）。
    if installments is not None:
        cleaned = _clean_installments(installments)
        sets.append("installments_json = ?")
        args.append(json.dumps(cleaned, ensure_ascii=False))
        if cleaned:
            # 有分期：定金比例同步成第一期，界面上「已收定金」
            # 才不会和分期表第一行显示两个数字。
            sets.append("deposit_percent = ?")
            args.append(float(cleaned[0]["percent"]))
        elif deposit_percent is None:
            # 明确清空分期、又没同时给新的定金比例 → 回到「不分期」的干净状态。
            # 若这次请求同时带了 deposit_percent，则让它走上面的分支写进去，
            # 不要在这里先归零再被覆盖（那只是白写一次，但会让日志难读）。
            sets.append("deposit_percent = ?")
            args.append(0.0)

    if clear_profile:
        sets.append("profile_id = NULL")
    elif profile_id is not None:
        get_profile(conn, profile_id)      # 不存在 → NO_PROFILE（400）
        sets.append("profile_id = ?")
        args.append(int(profile_id))
    if currency is not None:
        from .selection_fx import change_currency
        change_currency(conn, order, currency, manual_rate=fx_rate)
        # Even a currency-only edit updates the timestamp.
        sets.append("currency = ?")
        args.append(currency.strip().upper())
    if not sets:
        return {"changed": 0}
    sets.append("updated_at = ?")
    args.append(now or _ts())
    args.append(selection_id)
    conn.execute(f"UPDATE selection_orders SET {', '.join(sets)} WHERE id = ?", args)
    return {"changed": 1}


def delete_selection(conn: sqlite3.Connection, selection_id: int) -> dict:
    """删单。明细靠外键级联一起删，不会留孤立行。"""
    row = get_selection_row(conn, selection_id)
    conn.execute("DELETE FROM selection_orders WHERE id = ?", (selection_id,))
    return {"deleted": selection_id, "album_id": int(row["album_id"]),
            "title": row["title"]}


def selection_items(conn: sqlite3.Connection, selection_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM selection_items WHERE order_id = ? ORDER BY sort_order, id",
        (selection_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _unit_price_for(
    conn: sqlite3.Connection,
    album_id: int,
    product_id: int,
    variant_id: Optional[int],
    qty: int = 1,
) -> int:
    """
    这个「产品 + 型号」此刻的对外价（分，含册级规则）。

    报价必须用对外价而不是成本价 —— 客户看到的是加过价的数字，
    拿成本价填清单等于把底价直接发出去。
    """
    product = get_product(conn, product_id)
    # 选购单可以同时包含多本画册的商品。价格规则始终跟随产品所属画册，
    # 不能误用选购单主画册的加价比例。
    source_album_id = int(product["album_id"])
    rule = float(get_album(conn, source_album_id).rule_percent or 0)
    if product.get("pricing_mode") == "lump_sum":
        cents = _pricing.product_final(product, rule)
        if cents is None:
            raise MigrateError("UNPRICED", "总报价为面议或尚未填写，请为本张报价单填入实际单价")
        return int(cents)
    if variant_id is not None:
        row = conn.execute(
            "SELECT price_base_cents, price_override_cents, price_tiers_json, product_id"
            " FROM product_variants WHERE id = ?",
            (variant_id,),
        ).fetchone()
        if row is None:
            raise MigrateError("NO_VARIANT", f"型号 {variant_id} 不存在")
        if int(row["product_id"]) != int(product_id):
            raise MigrateError("CROSS_PRODUCT", "型号不属于该产品",
                               f"型号 {variant_id} 属于产品 {row['product_id']}")
        cents = _tier_price_for_qty(row, qty, rule)
    else:
        # 有型号的产品只能按型号报价：产品级价格在这种情况下不参与计算
        # （见 pricing 里的价格链），拿它填清单会得到一个画册里根本不存在的价。
        has_variants = conn.execute(
            "SELECT 1 FROM product_variants WHERE product_id = ? LIMIT 1",
            (product_id,),
        ).fetchone()
        if has_variants:
            raise MigrateError(
                "NEED_VARIANT", "这个产品按型号报价，请选择具体型号后再加入",
                f"product={product_id}",
            )
        row = conn.execute(
            "SELECT price_base_cents, price_override_cents FROM products WHERE id = ?",
            (product_id,),
        ).fetchone()
        cents = _pricing.final_cents(
            row["price_base_cents"], row["price_override_cents"], rule)
    if cents is None:
        raise MigrateError(
            "UNPRICED",
            "这一项还没有价格，先在产品页填好再放进选购单",
            f"product={product_id} variant={variant_id}",
        )
    return int(cents)


def _tier_price_for_qty(row: sqlite3.Row | dict, qty: int, rule: float) -> int | None:
    """Resolve a variant's hidden quantity tier, falling back to its normal price."""
    raw = row.get("price_tiers_json") if isinstance(row, dict) else row["price_tiers_json"]
    if isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except (TypeError, ValueError):
            decoded = []
        tiers = decoded if isinstance(decoded, list) else []
    else:
        tiers = raw if isinstance(raw, list) else []
    try:
        quantity = int(qty or 1)
    except (TypeError, ValueError):
        quantity = 1
    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        try:
            lower = int(tier.get("min_qty", tier.get("min", 1)))
            upper_raw = tier.get("max_qty", tier.get("max"))
            upper = int(upper_raw) if upper_raw not in (None, "") else None
            price = int(tier.get("price_cents", tier.get("price")))
        except (TypeError, ValueError):
            continue
        if lower < 1 or price < 0 or (upper is not None and upper < lower):
            continue
        if quantity >= lower and (upper is None or quantity <= upper):
            return _pricing.final_cents(price, None, rule)
    return _pricing.final_cents(row["price_base_cents"], row["price_override_cents"], rule)


def normalize_price_tiers(value) -> list[dict]:
    """Validate and canonicalize hidden quantity tiers."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise MigrateError("BAD_PRICE_TIERS", "阶梯价 JSON 无效") from exc
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise MigrateError("BAD_PRICE_TIERS", "阶梯价必须是数组")
    out = []
    previous_upper = 0
    def integer(v):
        if isinstance(v, bool) or not (isinstance(v, int) or isinstance(v, str) and v.isdecimal()):
            raise ValueError
        return int(v)
    for idx, tier in enumerate(value, 1):
        if not isinstance(tier, dict):
            raise MigrateError("BAD_PRICE_TIERS", f"第 {idx} 档必须是对象")
        try:
            lower = integer(tier.get("min_qty", tier.get("min")))
            upper_raw = tier.get("max_qty", tier.get("max"))
            upper = integer(upper_raw) if upper_raw not in (None, "") else None
            price = integer(tier.get("price_cents", tier.get("price")))
        except (TypeError, ValueError) as exc:
            raise MigrateError("BAD_PRICE_TIERS", f"第 {idx} 档数量和价格必须为整数") from exc
        if lower < 1 or price < 0 or (upper is not None and upper < lower):
            raise MigrateError("BAD_PRICE_TIERS", f"第 {idx} 档范围或价格无效")
        if previous_upper is None or lower <= previous_upper:
            raise MigrateError("BAD_PRICE_TIERS", "阶梯价区间不能重叠")
        out.append({"min_qty": lower, "max_qty": upper, "price_cents": price})
        previous_upper = upper
    return out


def matching_price_tier(value, qty: int) -> dict | None:
    for tier in normalize_price_tiers(value):
        if int(qty) >= tier["min_qty"] and (tier["max_qty"] is None or int(qty) <= tier["max_qty"]):
            return dict(tier)
    return None


def add_selection_item(
    conn: sqlite3.Connection,
    selection_id: int,
    product_id: int,
    variant_id: Optional[int] = None,
    qty: int = 1,
    unit: str = "套",
    unit_price_cents: Optional[int] = None,
    now: str = "",
    discount_percent: float = 0,
) -> dict:
    """
    往单里加一行。同一「产品 + 型号」已存在时合并数量，不新增一行。

    合并而不是堆行：客户询的是「H4 要 20 套」，连点两次得到 1 行 ×2
    比 2 行 ×1 更接近真实意思，也省掉一份清单里出现两条一样货的尴尬。
    """
    order = get_selection_row(conn, selection_id)
    album_id = int(order["album_id"])

    prod = conn.execute(
        "SELECT album_id,pricing_mode FROM products WHERE id = ?", (product_id,)
    ).fetchone()
    if prod is None:
        raise MigrateError("NO_PRODUCT", f"产品 {product_id} 不存在")
    source_album_id = int(prod["album_id"])
    mode = prod["pricing_mode"]
    if mode == "lump_sum":
        variant_id = None

    qty = int(qty or 1)
    if qty < 1:
        raise MigrateError("BAD_QTY", "数量至少为 1")
    unit = (unit or "套").strip()[:8] or "套"

    from .selection_fx import from_album
    original_price = (int(unit_price_cents) if unit_price_cents is not None
                      else _unit_price_for(conn, source_album_id, product_id, variant_id, qty=qty))
    tier_snapshot = {"manual": True} if unit_price_cents is not None else {}
    if variant_id is not None and unit_price_cents is None:
        tier_row = conn.execute("SELECT price_tiers_json FROM product_variants WHERE id=?", (variant_id,)).fetchone()
        if tier_row:
            tier_snapshot = matching_price_tier(tier_row["price_tiers_json"], qty) or {}
    price = (original_price if unit_price_cents is not None
             else from_album(conn, order, original_price, persist=True,
                             source_album_id=source_album_id))
    if price < 0:
        raise MigrateError("BAD_PRICE", "单价不能为负")
    pct = min(100.0, max(0.0, float(discount_percent or 0)))

    dup = conn.execute(
        "SELECT id, qty FROM selection_items"
        " WHERE order_id = ? AND product_id = ?"
        "   AND COALESCE(variant_id, 0) = COALESCE(?, 0) AND pricing_mode=?",
        (selection_id, product_id, variant_id, mode),
    ).fetchone()

    ts = now or _ts()
    if dup:
        update_selection_item(conn, int(dup["id"]), qty=int(dup["qty"]) + qty,
                              unit=unit, discount_percent=pct)
        # 合并时把行折扣一起带上：重复「加入」是「再要 20 套」，
        # 不是「再要 20 套但不打折」。
        item_id = int(dup["id"])
        merged = True
    else:
        row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS n FROM selection_items"
            " WHERE order_id = ?", (selection_id,),
        ).fetchone()
        item_id = int(conn.execute(
            "INSERT INTO selection_items"
            " (order_id, product_id, variant_id, qty, unit, unit_price_cents,"
            "  discount_percent, sort_order, created_at, pricing_mode, tier_snapshot_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (selection_id, product_id, variant_id, qty, unit, price, pct,
             int(row["n"]) + 1, ts, mode, json.dumps(tier_snapshot, ensure_ascii=False)),
        ).lastrowid)
        merged = False

        source_currency = (order["currency"] if unit_price_cents is not None
                           else get_album(conn, source_album_id).base_currency)
        conn.execute("UPDATE selection_items SET source_currency=?,source_unit_cents=? WHERE id=?",
                     (source_currency, original_price, item_id))

    conn.execute("UPDATE selection_orders SET updated_at = ? WHERE id = ?",
                 (ts, selection_id))
    return {"item_id": item_id, "merged": merged}


def _normalize_selection_bindings(conn: sqlite3.Connection, selection_id: int) -> None:
    """A binding group with fewer than two surviving rows is just a normal row."""
    conn.execute(
        "UPDATE selection_items SET binding_group_id=NULL"
        " WHERE order_id=? AND binding_group_id IS NOT NULL"
        " AND binding_group_id IN (SELECT binding_group_id FROM selection_items"
        " WHERE order_id=? AND binding_group_id IS NOT NULL"
        " GROUP BY binding_group_id HAVING COUNT(*) < 2)",
        (selection_id, selection_id),
    )


def bind_selection_items(conn: sqlite3.Connection, selection_id: int,
                         item_ids: Iterable[int], action: str = "bind") -> dict:
    """Bind selected rows into one visible group, or detach the selected rows."""
    get_selection_row(conn, selection_id)
    clean = list(dict.fromkeys(int(value) for value in item_ids))
    if not clean:
        raise MigrateError("NO_ITEMS_SELECTED", "请先选择清单商品")
    marks = ",".join("?" for _ in clean)
    rows = conn.execute(
        f"SELECT id FROM selection_items WHERE order_id=? AND id IN ({marks})",
        [selection_id, *clean],
    ).fetchall()
    if len(rows) != len(clean):
        raise MigrateError("NO_ITEM", "选中的商品不属于这张选购单")

    if action == "unbind":
        conn.execute(
            f"UPDATE selection_items SET binding_group_id=NULL"
            f" WHERE order_id=? AND id IN ({marks})",
            [selection_id, *clean],
        )
        _normalize_selection_bindings(conn, selection_id)
        group_id = None
    elif action == "bind":
        if len(clean) < 2:
            raise MigrateError("BIND_NEEDS_TWO_ITEMS", "至少选择两个商品才能绑定")
        row = conn.execute(
            "SELECT COALESCE(MAX(binding_group_id),0)+1 FROM selection_items WHERE order_id=?",
            (selection_id,),
        ).fetchone()
        group_id = int(row[0])
        conn.execute(
            f"UPDATE selection_items SET binding_group_id=?"
            f" WHERE order_id=? AND id IN ({marks})",
            [group_id, selection_id, *clean],
        )
        _normalize_selection_bindings(conn, selection_id)
    else:
        raise MigrateError("BAD_BIND_ACTION", "绑定操作无效")

    conn.execute("UPDATE selection_orders SET updated_at=? WHERE id=?",
                 (_ts(), selection_id))
    return {"changed": len(clean), "binding_group_id": group_id,
            "item_ids": clean, "action": action}


def update_selection_item(
    conn: sqlite3.Connection,
    item_id: int,
    qty: Optional[int] = None,
    unit: Optional[str] = None,
    unit_price_cents: Optional[int] = None,
    discount_percent: Optional[float] = None,
    unit_reduction_cents: Optional[int] = None,
) -> dict:
    row = conn.execute(
        "SELECT * FROM selection_items WHERE id = ?", (item_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ITEM", f"明细 {item_id} 不存在")

    sets: list[str] = []
    args: list = []
    if discount_percent is not None and unit_reduction_cents is not None:
        raise MigrateError("DISCOUNT_CONFLICT", "百分比折扣与每件减免只能使用一种")
    new_price = int(row["unit_price_cents"])
    order = get_selection_row(conn, int(row["order_id"]))
    if qty is not None:
        if int(qty) < 1:
            raise MigrateError("BAD_QTY", "数量至少为 1")
        sets.append("qty = ?")
        args.append(int(qty))
        # Explicit quantity edits re-evaluate this row only; unrelated catalogue
        # edits never rewrite stored quotations. Manual unit prices stay manual.
        saved_tier = _load_json_obj(row["tier_snapshot_json"])
        if row["variant_id"] is not None and saved_tier.get("manual") is not True and unit_price_cents is None:
            variant = conn.execute("SELECT * FROM product_variants WHERE id=?", (row["variant_id"],)).fetchone()
            if variant and normalize_price_tiers(variant["price_tiers_json"]):
                product = get_product(conn, int(row["product_id"]))
                aid = int(product["album_id"])
                original = _unit_price_for(conn, aid, int(row["product_id"]), int(row["variant_id"]), qty=int(qty))
                from .selection_fx import from_album
                new_price = from_album(conn, order, original, source_album_id=aid)
                tier = matching_price_tier(variant["price_tiers_json"], int(qty)) or {}
                sets.extend(["unit_price_cents=?", "source_unit_cents=?", "source_currency=?", "tier_snapshot_json=?"])
                args.extend([new_price, original, get_album(conn, aid).base_currency, json.dumps(tier)])
    if unit is not None:
        sets.append("unit = ?")
        args.append((unit or "套").strip()[:8] or "套")
    if unit_price_cents is not None:
        if int(unit_price_cents) < 0:
            raise MigrateError("BAD_PRICE", "单价不能为负")
        sets.append("unit_price_cents = ?")
        args.append(int(unit_price_cents))
        new_price = int(unit_price_cents)
        sets.append("tier_snapshot_json=?")
        args.append('{"manual":true}')
        order = get_selection_row(conn, int(row["order_id"]))
        sets.extend(["source_unit_cents = ?", "source_currency = ?"])
        args.extend([int(unit_price_cents), order["currency"]])
    if discount_percent is not None:
        # 夹到 0–100：负数折扣等于加价，超过 100 等于倒贴。
        # 这里夹而不是报错 —— 前端用滑杆/步进器，输错一个数字直接 400
        # 会让用户以为整行都没保存；夹一下更符合「临时让价」的动作预期。
        v = min(100.0, max(0.0, float(discount_percent)))
        sets.append("discount_percent = ?")
        args.append(v)
        sets.append("unit_reduction_cents = 0")
        sets.extend(["source_reduction_cents=0", "source_reduction_currency=?"])
        args.append(order["currency"])
    if unit_reduction_cents is not None:
        reduction = int(unit_reduction_cents)
        price = new_price
        if reduction < 0 or reduction > price:
            raise MigrateError("BAD_REDUCTION", "每件减免不能超过单价")
        sets.append("unit_reduction_cents = ?")
        args.append(reduction)
        sets.append("discount_percent = 0")
        sets.extend(["source_reduction_cents=?", "source_reduction_currency=?"])
        args.extend([reduction, order["currency"]])
    reduction_after = (int(unit_reduction_cents) if unit_reduction_cents is not None
                       else 0 if discount_percent is not None else int(row["unit_reduction_cents"] or 0))
    if reduction_after > new_price:
        raise MigrateError("BAD_REDUCTION", "每件减免超过新单价，请先调整减免金额")
    if not sets:
        return {"changed": 0, "order_id": int(row["order_id"])}

    args.append(item_id)
    conn.execute(f"UPDATE selection_items SET {', '.join(sets)} WHERE id = ?", args)
    conn.execute("UPDATE selection_orders SET updated_at = ? WHERE id = ?",
                 (_ts(), int(row["order_id"])))
    return {"changed": 1, "order_id": int(row["order_id"])}


def sync_selection_prices(conn: sqlite3.Connection, selection_id: int) -> int:
    """Explicitly refresh row prices and their source anchors on both clients."""
    data = selection_detail(conn, selection_id)
    changed = 0
    for it in data["items"]:
        current = it.get("current_unit_price_cents")
        if current is None:
            continue
        aid = it["source_album_id"]
        original = _unit_price_for(conn, aid, it["product_id"], it.get("variant_id"), qty=it["qty"])
        tier = {}
        if it.get("variant_id"):
            row = conn.execute("SELECT price_tiers_json FROM product_variants WHERE id=?", (it["variant_id"],)).fetchone()
            tier = matching_price_tier(row[0], it["qty"]) or {}
        if int(current) != int(it["unit_price_cents"]):
            update_selection_item(conn, it["id"], unit_price_cents=int(current))
            changed += 1
        conn.execute("UPDATE selection_items SET source_currency=?,source_unit_cents=?,tier_snapshot_json=? WHERE id=?",
                     (get_album(conn, aid).base_currency, original, json.dumps(tier), it["id"]))
    return changed


def delete_selection_item(conn: sqlite3.Connection, item_id: int) -> dict:
    row = conn.execute(
        "SELECT order_id FROM selection_items WHERE id = ?", (item_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ITEM", f"明细 {item_id} 不存在")
    conn.execute("DELETE FROM selection_items WHERE id = ?", (item_id,))
    _normalize_selection_bindings(conn, int(row["order_id"]))
    conn.execute("UPDATE selection_orders SET updated_at = ? WHERE id = ?",
                 (_ts(), int(row["order_id"])))
    return {"deleted": item_id, "order_id": int(row["order_id"])}


def preserve_selection_item(conn: sqlite3.Connection, item_id: int,
                            unit_price_cents: int) -> dict:
    """把某个明细的单价刷成当前价（用户确认「按新价重算」时调用）。"""
    return update_selection_item(conn, item_id, unit_price_cents=unit_price_cents)


def selection_detail(conn: sqlite3.Connection, selection_id: int) -> dict:
    """
    一张单的完整视图：单头 + 明细（带产品名/型号/图片/当前价）+ 合计。

    图片取「型号图优先、产品图兜底」：客户对 H4 的认知就是那张 H4 的照片，
    拿系列全家福当 H4 的配图会让他对不上货。
    """
    order = get_selection_row(conn, selection_id)
    album_id = int(order["album_id"])
    album = get_album(conn, album_id)
    rule = float(album.rule_percent or 0)

    rows = conn.execute(
        _SELECTION_ITEM_SQL + " WHERE si.order_id = ? ORDER BY si.sort_order, si.id",
        (selection_id,),
    ).fetchall()

    # 明细可以来自多本画册。每本的价格规则、参数与图片仍读取其来源画册，
    # 主画册只负责单据抬头、币种目标和公司资料。
    source_data = {}
    for source_id in {int(r["product_album_id"]) for r in rows}:
        specs = _album_specs(conn, source_id)
        vmap = variants_map(conn, source_id, specs)
        source_data[source_id] = {
            "specs": specs,
            "variants": vmap,
            "images": image_map(conn, source_id),
            "variant_images": variant_image_map(conn, source_id),
            "prices": {p["id"]: p for p in list_prices(conn, source_id)},
        }

    items = []
    for r in rows:
        d = dict(r)
        product_album_id = int(d["product_album_id"])
        source = source_data[product_album_id]
        rule = float(d.get("product_rule") or 0)
        vid = d["variant_id"]
        if vid is not None:
            current = _tier_price_for_qty({"price_base_cents": d["v_base"],
                                       "price_override_cents": d["v_override"],
                                       "price_tiers_json": d.get("v_tiers_json") or "[]"},
                                      int(d["qty"]), rule)
            imgs = (source["variant_images"].get(int(vid))
                    or source["images"].get(int(d["product_id"])) or [])
        else:
            current = _pricing.final_cents(d["p_base"], d["p_override"], rule)
            imgs = source["images"].get(int(d["product_id"])) or []
        if d.get("pricing_mode") == "lump_sum":
            current = source["prices"].get(int(d["product_id"]), {}).get("final_cents")
        from .selection_fx import from_album
        try:
            current = from_album(conn, order, current,
                                 source_currency=d.get("product_currency"))
        except MigrateError:
            current = None
        price = int(d["unit_price_cents"])
        pct = float(d.get("discount_percent") or 0)
        # 单价列显示折后价、小计 = 折后单价 × 数量：客户拿计算器一按
        # 就对得上。取整顺序见 selection_money 的模块注释。
        reduction = int(d.get("unit_reduction_cents") or 0)
        eff = _money.line_unit_cents(price, pct, reduction)
        subtotal = eff * int(d["qty"])
        items.append({
            "id": int(d["id"]),
            "product_id": int(d["product_id"]),
            "variant_id": vid,
            "qty": int(d["qty"]),
            "unit": d["unit"] or "套",
            "unit_price_cents": price,          # 加入时的原价快照
            "discount_percent": pct,
            "unit_reduction_cents": reduction,
            "tier_snapshot": _load_json_obj(d.get("tier_snapshot_json")) if d.get("tier_snapshot_json") else {},
            "effective_unit_cents": eff,        # 折扣后单价（报价单显示这个）
            "subtotal_cents": subtotal,
            "gross_cents": price * int(d["qty"]),  # 折扣前小计
            "product_name": d["product_name"] or d["product_sku"] or "未命名产品",
            "product_sku": d["product_sku"] or "",
            # 型号显示名：没填名称时用 code，两者都空时为空串
            "variant_code": d["variant_code"] or "",
            "variant_name": d["variant_name"] or (d["variant_code"] or ""),
            "variant_label": "总报价" if d.get("pricing_mode") == "lump_sum" else _variant_label(d["variant_code"], d["variant_name"]),
            "pricing_mode": d.get("pricing_mode", "per_variant"),
            "visible": bool(d["p_visible"]) and (
                vid is None or bool(d["v_visible"])),
            "current_unit_price_cents": current,
            "price_changed": (current is not None
                              and int(current) != int(d["unit_price_cents"])),
            "image_id": int(imgs[0]["id"]) if imgs else None,
            # 出图（选购单长图）要按「落盘名」直接读文件，比再查一次库省事。
            # 只给名字不给路径：路径由 images.path_of 统一拼，
            # 免得这里和磁盘布局各记一套。
            "image_stored": (imgs[0].get("stored") if imgs else "") or "",
            "has_price": current is not None,
            "binding_group_id": d.get("binding_group_id"),
            "source_album_id": product_album_id,
            "source_album_name": d.get("product_album_name") or "",
            "source_currency": d.get("product_currency") or "",
            "spec": effective_spec(
                source["specs"].get(int(d["product_id"]), {}),
                next((v.get("spec") for v in source["variants"].get(int(d["product_id"]), [])
                      if int(v["id"]) == int(vid)), None) if vid is not None else None),
        })

    inst = _installments_of(order)
    totals = _money.order_totals(
        items,
        discount_cents=order.get("discount_cents") or 0,
        freight_cents=order.get("freight_cents") or 0,
        tax_percent=order.get("tax_percent") or 0,
        tax_included=bool(order.get("tax_included")),
        deposit_percent=order.get("deposit_percent") or 0,
        installment_percents=[x["percent"] for x in inst],
        installment_labels=[x["label"] for x in inst],
    )

    # 单号补进 order：**这是唯一来源**，下游（长图副标题、文件名、
    # Excel 的 PI No.）一律读 order["no"]，不再各自拼 ——
    # 之前三处都在读一个不存在的键，见 selection_no() 的注释。
    order["no"] = order.get("order_no") or selection_no(selection_id)
    order["order_date"] = order.get("order_date") or (order.get("created_at") or "")[:10]
    order["customer_info"] = _load_json_obj(order.get("customer_info_json"))
    order["clauses"] = _load_json_list(order.get("clauses_json"))

    return {
        "order": order,
        "album": {"id": album.id, "name": album.name,
                  "base_currency": album.base_currency,
                  "rule_percent": album.rule_percent,
                  # 册级品牌资源：报价单表头要用 LOGO。
                  # 只给「有没有」，图本身由专门的 view 接口按 id 取。
                  "logo_uploaded": bool(album_asset_flag(conn, album_id, "logo")),
                  },
        "profile": _resolve_order_profile(conn, order),
        "items": items,
        "count": len(items),
        "qty_total": totals["qty_total"],
        "subtotal_cents": totals["subtotal_cents"],
        "total_cents": totals["total_cents"],
        "totals": totals,
        "currency": order["currency"] or album.base_currency,
    }


def album_asset_flag(conn: sqlite3.Connection, album_id: int, kind: str) -> str:
    """册级品牌资源的落盘名（空串 = 没上传）。给需要判断有无的调用方用。"""
    col = {"cover": "cover_stored", "logo": "logo_stored",
           "custlogo": "custlogo_stored"}.get(kind)
    if col is None:
        return ""
    row = conn.execute(
        f"SELECT {col} AS v FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    return (row["v"] or "") if row is not None else ""


def _resolve_order_profile(conn: sqlite3.Connection,
                           order: dict) -> Optional[dict]:
    """
    这张单该用哪张名片。

    单据指定了 profile_id 就用它；没指定（老单子、或用户没选）用默认身份。
    指定的那张被删了（外键置 NULL）同样回落到默认 —— 单子还在，
    只是抬头换成了当前默认的人。
    """
    pid = order.get("profile_id")
    if pid:
        try:
            return get_profile(conn, int(pid))
        except MigrateError:
            pass                      # 指向已删身份，回落
    return default_profile(conn)


def _variant_label(code, name) -> str:
    """型号的一行显示：有名称时「H4 · LED 远光 6000K」，没有就只给 code。"""
    code = (code or "").strip()
    name = (name or "").strip()
    if code and name and name != code:
        return f"{code} · {name}"
    return code or name


# ------------------------------------------------- 画册类型与跨册引用（1.3.0）

#: 画册类型的白名单。'' 与未知值一律当 normal —— 老库补列后可能被外部工具写脏。
ALBUM_KINDS = ("normal", "packaging")


def album_kind(conn: sqlite3.Connection, album_id: int) -> str:
    row = conn.execute(
        "SELECT kind FROM albums WHERE id = ?", (album_id,)
    ).fetchone()
    if row is None:
        raise MigrateError("NO_ALBUM", f"画册 {album_id} 不存在")
    k = (row["kind"] or "").strip()
    return k if k in ALBUM_KINDS else "normal"


def set_album_kind(conn: sqlite3.Connection, album_id: int, kind: str) -> dict:
    """
    改画册类型。normal ↔ packaging 可来回切，不删任何数据。

    切回 normal 时**保留** album_refs 记录：用户只是想隐藏入口，
    过两天改回来不该发现引用全没了。引用不参与打包，留着零成本。
    """
    k = (kind or "").strip()
    if k not in ALBUM_KINDS:
        raise MigrateError("BAD_KIND", f"未知画册类型 {kind!r}",
                           f"合法值：{' / '.join(ALBUM_KINDS)}")
    get_album(conn, album_id)
    conn.execute("UPDATE albums SET kind = ?, updated_at = ? WHERE id = ?",
                 (k, _ts(), album_id))
    # 不 bump_revision：类型只决定界面入口，不改变打包产物内容。
    return album_summary(conn, album_id)


def list_refs(conn: sqlite3.Connection, album_id: int) -> list[dict]:
    """
    这本画册引用进来的产品（来自别的画册）。

    每条带上「源画册 id / 名字」与「源画册的册级规则」：
    被引用产品的对外价必须按**它自己那本画册**的规则算，不能套用
    包装盒画册的规则 —— 同一款灯在灯画册里报 188，在盒画册里
    不该因为盒画册定了 15% 就变成另一个数字。
    """
    rows = conn.execute(
        """
        SELECT r.product_id, r.sort_order,
               p.album_id   AS src_album_id,
               p.sku, p.name, p.category,
               p.price_base_cents, p.price_override_cents, p.price_visible,
               p.pricing_mode, p.lump_type, p.lump_price_cents,
               p.lump_min_cents, p.lump_max_cents, p.lump_note,
               p.spec_json,
               a.name       AS src_album_name,
               a.base_currency AS src_currency,
               a.rule_percent  AS src_rule
          FROM album_refs r
          JOIN products p ON p.id = r.product_id
          JOIN albums   a ON a.id = p.album_id
         WHERE r.album_id = ?
         ORDER BY r.sort_order, r.id
        """,
        (album_id,),
    ).fetchall()

    out: list[dict] = []
    for r in rows:
        d = dict(r)
        raw = d.pop("spec_json", None)
        d["spec"] = _read_params(conn, "product_param", "product_id",
                                  int(d["product_id"]), raw)
        d["rule_percent"] = float(d.pop("src_rule") or 0)
        d["variants"] = list_variants(conn, int(d["product_id"]))
        _pricing.attach([d], d["rule_percent"], d["src_currency"])
        out.append(d)
    return out


def add_refs(conn: sqlite3.Connection, album_id: int,
             product_ids: Iterable[int]) -> dict:
    """
    把别的画册里的产品引用进来。已存在则跳过（幂等）。

    拒绝两种情况：
      * 引用自己这本画册的产品 —— 那本来就在册里，引用等于重复一行；
      * 产品不存在 —— 静默跳过会让前端以为加成功了。
    """
    get_album(conn, album_id)

    # 先全量校验，再落库。若边插边校验，后面的 id 不合法时前面的已经写进去，
    # 只能靠外层事务回滚 —— 而 add_refs 也会被脚本直接调用（没有事务包装），
    # 那时就会留下半批数据。先验后写是这里唯一的正确顺序。
    clean: list[int] = []
    missing: list[int] = []
    belong_here: list[int] = []
    for raw in product_ids:
        try:
            pid = int(raw)
        except (TypeError, ValueError):
            missing.append(-1)
            continue
        p = conn.execute(
            "SELECT album_id FROM products WHERE id = ?", (pid,)
        ).fetchone()
        if p is None:
            missing.append(pid)
        elif int(p["album_id"]) == int(album_id):
            belong_here.append(pid)
        elif pid not in clean:
            clean.append(pid)

    if missing:
        raise MigrateError("NO_PRODUCT", "有产品不存在", f"id={missing}")
    if belong_here:
        raise MigrateError(
            "REF_SELF_ALBUM", "这本画册自己的产品不需要引用",
            f"id={belong_here}")

    ts = _ts()
    added: list[int] = []
    skipped: list[int] = []

    row = conn.execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS n FROM album_refs WHERE album_id = ?",
        (album_id,),
    ).fetchone()
    order = int(row["n"]) + 1

    for pid in clean:
        exists = conn.execute(
            "SELECT 1 FROM album_refs WHERE album_id = ? AND product_id = ?",
            (album_id, pid),
        ).fetchone()
        if exists:
            skipped.append(pid)
            continue
        conn.execute(
            "INSERT INTO album_refs (album_id, product_id, sort_order, created_at)"
            " VALUES (?, ?, ?, ?)",
            (album_id, pid, order, ts),
        )
        order += 1
        added.append(pid)

    return {"added": added, "skipped": skipped}


def remove_ref(conn: sqlite3.Connection, album_id: int, product_id: int) -> dict:
    """取消一条引用。引用不存在时不报错 —— 连点两下删除不该弹红字。"""
    cur = conn.execute(
        "DELETE FROM album_refs WHERE album_id = ? AND product_id = ?",
        (album_id, int(product_id)),
    )
    return {"removed": int(product_id), "changed": int(cur.rowcount or 0)}


def clear_refs(conn: sqlite3.Connection, album_id: int) -> dict:
    cur = conn.execute("DELETE FROM album_refs WHERE album_id = ?", (album_id,))
    return {"cleared": int(cur.rowcount or 0)}


def ref_candidates(conn: sqlite3.Connection, album_id: int,
                   q: str = "", limit: int = 200) -> list[dict]:
    """
    可以作为引用源的产品：**别的**画册里的产品。

    按 sku / 名称 / 品类模糊匹配。带源画册名，因为同一款灯在多本册里
    各有一个 SKU 是很常见的事，只给产品名用户分不出该挑哪一个。
    """
    kw = (q or "").strip()
    like = f"%{kw}%"
    params: list = [int(album_id)]
    where = "p.album_id <> ?"
    if kw:
        where += " AND (p.sku LIKE ? OR p.name LIKE ? OR p.category LIKE ?)"
        params += [like, like, like]
    params.append(int(limit))

    rows = conn.execute(
        f"""
        SELECT p.id, p.album_id, p.sku, p.name, p.category,
               p.price_base_cents, p.price_override_cents, p.price_visible,
               a.name AS album_name, a.base_currency, a.rule_percent
          FROM products p
          JOIN albums a ON a.id = p.album_id
         WHERE {where}
         ORDER BY a.name, p.sort_order, p.id
         LIMIT ?
        """,
        params,
    ).fetchall()

    out = []
    for r in rows:
        d = dict(r)
        rule = float(d.get("rule_percent") or 0)
        d["final_cents"] = _pricing.final_cents(
            d["price_base_cents"], d["price_override_cents"], rule)
        d["unpriced"] = (d["price_base_cents"] is None
                         and d["price_override_cents"] is None)
        out.append(d)
    return out

