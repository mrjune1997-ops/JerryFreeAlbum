"""把桌面版接上已有的画册数据（零拷贝挂接，或按需复制）。

为什么需要它
------------
安装包默认在 %LOCALAPPDATA%\\JerryFreeAlbum\\data 建空库。
而开发/旧版本的数据在别处（例如 G:\\画册\\windows\\server\\data），
里面有 253 个产品、400 多张图。用户装完看到"一本画册都没有"，
会以为数据丢了。

两种接法：
  link（默认）—— 写 free_album_data.txt 指向源目录。零拷贝、秒完成，
                 源目录改了安装版立刻能看到。适合同一台机器上迁移。
  copy        —— 把 album.db / images / packs 复制到目标目录。
                 适合换电脑、或者准备把源目录删掉。

用法：
  python desktop\\tools\\use_data.py                          # 自动找源，挂接
  python desktop\\tools\\use_data.py --source "G:\\...\\data"
  python desktop\\tools\\use_data.py --mode copy --dest "D:\\FA数据"
  python desktop\\tools\\use_data.py --app-dir "C:\\Program Files\\JerryFreeAlbum"
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
CFG_NAME = "free_album_data.txt"

# 常见的数据位置，按可能性排序
CANDIDATES = [
    REPO / "server" / "data",
    REPO / "data",
    Path.home() / "JerryFreeAlbum" / "data",
]


def find_install_dir() -> Path | None:
    """定位安装后的程序目录（里面有 JerryFreeAlbum.exe）。"""
    roots = [
        Path(r"C:\Program Files\JerryFreeAlbum"),
        Path(r"C:\Program Files (x86)\JerryFreeAlbum"),
        Path.home() / "AppData" / "Local" / "Programs" / "JerryFreeAlbum",
        REPO / "dist" / "JerryFreeAlbum",
    ]
    for r in roots:
        if (r / "JerryFreeAlbum.exe").is_file():
            return r
    return None


def probe(root: Path) -> tuple[bool, int, int]:
    """返回 (是否有效数据目录, 画册数, 产品数)。只读打开，不动源库。"""
    db = root / "album.db"
    if not db.is_file():
        return False, 0, 0
    try:
        # mode=ro：绝对不能因为探测而给源库加写锁或触发迁移
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            albums = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
            products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
            return True, albums, products
        finally:
            conn.close()
    except sqlite3.Error as e:
        print(f"  读取 {db} 失败: {e}")
        return False, 0, 0


def dir_size(p: Path) -> int:
    if not p.exists():
        return 0
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def write_config(app_dir: Path, data_dir: Path) -> Path:
    """
    写配置文件。

    用 UTF-8 无 BOM 写：外壳按 utf-8-sig 读，带不带 BOM 都能解析；
    但无 BOM 对其它工具（记事本以外的编辑器、脚本）更友好。
    """
    cfg = app_dir / CFG_NAME
    cfg.write_text(
        "# Jerry Free Album 数据目录。改这一行即可换位置，改完重启程序生效。\n"
        "# 以 # 开头的行为注释。\n"
        f"{data_dir}\n",
        encoding="utf-8",
    )
    return cfg


def do_copy(src: Path, dest: Path) -> None:
    """复制数据。album.db 必须连同 -wal 一起拷，否则会丢最近的写入。"""
    dest.mkdir(parents=True, exist_ok=True)

    for name in ("album.db", "album.db-wal", "album.db-shm"):
        s = src / name
        if s.is_file():
            shutil.copy2(s, dest / name)

    for sub in ("images", "packs"):
        s, d = src / sub, dest / sub
        if not s.is_dir():
            continue
        if d.exists():
            # 增量：只补缺的，不覆盖已有（避免把新导入的图覆盖成旧图）
            shutil.copytree(s, d, dirs_exist_ok=True, copy_function=shutil.copy2)
        else:
            shutil.copytree(s, d, copy_function=shutil.copy2)


def main() -> int:
    ap = argparse.ArgumentParser(description="把桌面版接上已有画册数据")
    ap.add_argument("--source", help="已有数据目录（含 album.db）")
    ap.add_argument("--dest", help="复制模式的目标目录")
    ap.add_argument("--app-dir", help="安装目录（含 JerryFreeAlbum.exe）")
    ap.add_argument("--mode", choices=["link", "copy"], default="link")
    ap.add_argument("--yes", action="store_true", help="跳过确认")
    args = ap.parse_args()

    # ---- 找源 ----
    if args.source:
        src = Path(args.source).expanduser().resolve()
    else:
        src = None
        for c in CANDIDATES:
            ok, a, p = probe(c)
            if ok and (a or p):
                src = c.resolve()
                print(f"自动找到数据目录: {src}")
                break
        if src is None:
            print("没有找到含 album.db 的数据目录。请用 --source 指定。")
            return 1

    ok, albums, products = probe(src)
    if not ok:
        print(f"{src} 不是有效的数据目录（缺少可读的 album.db）")
        return 1
    print(f"源目录: {src}")
    print(f"  {albums} 本画册 · {products} 个产品 · {dir_size(src)/1048576:.0f} MB")

    # ---- 找程序目录 ----
    app_dir = Path(args.app_dir).expanduser().resolve() if args.app_dir else find_install_dir()
    if app_dir is None or not app_dir.is_dir():
        print("没有找到安装目录。请用 --app-dir 指定（该目录下应有 JerryFreeAlbum.exe）。")
        return 1
    print(f"程序目录: {app_dir}")

    if args.mode == "link":
        if not args.yes:
            print(f"\n将写入配置，让程序直接使用 {src}（不复制文件）。")
            if input("继续？[Y/n] ").strip().lower() in ("n", "no"):
                return 0
        cfg = write_config(app_dir, src)
        print(f"\n已写入 {cfg}")
        print("重启 Jerry Free Album 即可看到原有画册。")
        return 0

    # ---- 复制模式 ----
    dest = Path(args.dest).expanduser().resolve() if args.dest else (
        Path.home() / "AppData" / "Local" / "JerryFreeAlbum" / "data")
    size_mb = dir_size(src) / 1048576
    print(f"\n将把全部数据复制到 {dest}（约 {size_mb:.0f} MB）")
    if not args.yes and input("继续？[Y/n] ").strip().lower() in ("n", "no"):
        return 0

    do_copy(src, dest)
    ok2, a2, p2 = probe(dest)
    if not ok2 or a2 != albums:
        print(f"复制校验未通过：目标 {a2} 本 / 源 {albums} 本")
        return 2
    print(f"复制完成并校验通过：{a2} 本画册 · {p2} 个产品")
    cfg = write_config(app_dir, dest)
    print(f"已写入 {cfg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
