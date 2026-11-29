"""构建辅助：生成 / 刷新 exe 图标。

内联在 PowerShell 里会因引号转义而失败，独立成文件更稳，
也方便单独重跑（换配色只改这里）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def build(path: Path) -> None:
    s = 256
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    # 圆角底板 + 品牌蓝
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=56, fill=(0, 113, 227, 255))

    # 三条横杠：画册 / 图层的意象，宽度递减形成视觉重心
    y = 84
    for i, (x0, x1) in enumerate([(58, 180), (58, 136), (58, 100)]):
        d.rounded_rectangle([x0, y, x1, y + 16], radius=8,
                            fill=(255, 255, 255, 255 if i == 0 else 210))
        y += 34

    # 右下角小块：暗示"产品卡"
    d.rounded_rectangle([150, 196, 198, 232], radius=10, fill=(255, 255, 255, 120))

    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, sizes=SIZES)
    im.save(path.with_suffix(".png"))


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("desktop/app.ico")
    build(target)
    print(f"图标已生成: {target}")
