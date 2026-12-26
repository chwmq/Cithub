# Copyright (c) 2026 CHWMQ
# GitHub: https://github.com/chwmq
# Website: https://chwmq.github.io

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SOURCE = ASSETS / "icon.png"
TARGET = ASSETS / "app.ico"
SIZES = (16, 24, 32, 48, 64, 128, 256)

def main() -> int:
    if not SOURCE.is_file():
        print(f"找不到图标源文件：{SOURCE}")
        return 1
    img = Image.open(SOURCE).convert("RGBA")
    w, h = img.size
    side = max(w, h)
    if w != h:
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.paste(img, ((side - w) // 2, (side - h) // 2))
        img = canvas
    if side < 256:
        img = img.resize((256, 256), Image.LANCZOS)
    img.save(TARGET, format="ICO", sizes=[(s, s) for s in SIZES])
    print(f"已生成 {TARGET}（{', '.join(str(s) for s in SIZES)} px）")
    return 0

if __name__ == "__main__":
    sys.exit(main())
