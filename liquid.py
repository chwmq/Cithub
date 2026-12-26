# Copyright (c) 2026 CHWMQ
# GitHub: https://github.com/chwmq
# Website: https://chwmq.github.io

from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

_SCALE = 1.0

_FONT_FILES = {
    "reg": ("msyh.ttc", 0),
    "bold": ("msyhbd.ttc", 0),
    "light": ("msyhl.ttc", 0),
    "mono": ("consola.ttf", 0),
    "monobold": ("consolab.ttf", 0),
    "symbol": ("seguisym.ttf", 0),
}

def init_scale(scale: float) -> None:
    global _SCALE
    _SCALE = max(1.0, float(scale))

def scale() -> float:
    return _SCALE

def p(v: float) -> int:
    return max(1, int(round(v * _SCALE)))

def pfloat(v: float) -> float:
    return v * _SCALE

def _font_path(name: str) -> str:
    base = Path("C:/Windows/Fonts")
    fname, _idx = _FONT_FILES.get(name, _FONT_FILES["reg"])
    candidate = base / fname
    if candidate.is_file():
        return str(candidate)
    fallback = base / "msyh.ttc"
    if fallback.is_file():
        return str(fallback)
    return fname

@lru_cache(maxsize=96)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    size = max(6, int(size))
    try:
        return ImageFont.truetype(_font_path(kind), size)
    except Exception:
        return ImageFont.load_default()

def text_w(text: str, fnt) -> float:
    try:
        return fnt.getlength(text)
    except Exception:
        return len(text) * 8.0

def fit_text(text: str, fnt, max_w: float) -> str:
    if max_w <= 0:
        return ""
    if text_w(text, fnt) <= max_w:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_w(text[:mid] + ell, fnt) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ell if lo > 0 else ell

@lru_cache(maxsize=512)
def wrap_text(text: str, kind: str, size: int, max_w: int):
    fnt = font(kind, size)
    lines = []
    for para in str(text).splitlines() or [""]:
        cur = ""
        for ch in para:
            if ch == "\n":
                lines.append(cur)
                cur = ""
                continue
            if text_w(cur + ch, fnt) <= max_w or not cur:
                cur += ch
            else:
                lines.append(cur)
                cur = ch
        lines.append(cur)
    return tuple(lines) or ("",)

@lru_cache(maxsize=128)
def vertical_gradient(w: int, h: int, top, bottom, mode: str = "RGB") -> Image.Image:
    w, h = max(1, int(w)), max(1, int(h))
    if mode == "L":
        strip = Image.new("L", (1, 64))
        px = strip.load()
        for y in range(64):
            k = y / 63.0
            px[0, y] = int(round(top * (1 - k) + bottom * k))
        return strip.resize((w, h), Image.BILINEAR)
    strip = Image.new("RGB", (1, 64))
    px = strip.load()
    for y in range(64):
        k = y / 63.0
        px[0, y] = tuple(int(round(top[i] * (1 - k) + bottom[i] * k)) for i in range(3))
    return strip.resize((w, h), Image.BILINEAR)

@lru_cache(maxsize=128)
def horizontal_gradient(w: int, h: int, left: tuple, right: tuple) -> Image.Image:
    w, h = max(1, int(w)), max(1, int(h))
    strip = Image.new("RGB", (64, 1))
    px = strip.load()
    for x in range(64):
        k = x / 63.0
        px[x, 0] = tuple(int(round(left[i] * (1 - k) + right[i] * k)) for i in range(3))
    return strip.resize((w, h), Image.BILINEAR)

@lru_cache(maxsize=96)
def _raw_round_mask(w: int, h: int, r: int) -> Image.Image:
    ss = 3
    big = Image.new("L", (w * ss, h * ss), 0)
    d = ImageDraw.Draw(big)
    d.rounded_rectangle([0, 0, w * ss - 1, h * ss - 1], radius=min(r, min(w, h) // 2) * ss, fill=255)
    return big.resize((w, h), Image.LANCZOS)

def round_mask(w: int, h: int, r: int) -> Image.Image:
    w, h = max(1, int(w)), max(1, int(h))
    r = max(0, int(r))
    if r <= 0:
        return Image.new("L", (w, h), 255)
    return _raw_round_mask(w, h, r)

@lru_cache(maxsize=64)
def _raw_circle_mask(d: int) -> Image.Image:
    ss = 3
    big = Image.new("L", (d * ss, d * ss), 0)
    ImageDraw.Draw(big).ellipse([0, 0, d * ss - 1, d * ss - 1], fill=255)
    return big.resize((d, d), Image.LANCZOS)

def circle_mask(d: int) -> Image.Image:
    return _raw_circle_mask(max(1, int(d)))

@lru_cache(maxsize=64)
def _ring_mask_cached(w: int, h: int, r: int, thickness: int) -> Image.Image:
    ss = 3
    W, H, T = w * ss, h * ss, thickness * ss
    outer = Image.new("L", (W, H), 0)
    ImageDraw.Draw(outer).rounded_rectangle([0, 0, W - 1, H - 1], radius=min(r, min(w, h) // 2) * ss, fill=255)
    inner = Image.new("L", (W, H), 0)
    rr = max(1, (min(r, min(w, h) // 2) - thickness)) * ss
    ImageDraw.Draw(inner).rounded_rectangle([T, T, W - 1 - T, H - 1 - T], radius=rr, fill=255)
    ring = ImageChops.subtract(outer, inner)
    return ring.resize((w, h), Image.LANCZOS)

def ring_mask(w: int, h: int, r: int, thickness: int) -> Image.Image:
    w, h = max(1, int(w)), max(1, int(h))
    thickness = max(1, int(thickness))
    r = max(0, min(int(r), min(w, h) // 2))
    return _ring_mask_cached(w, h, r, thickness)

@lru_cache(maxsize=8)
def _radial_base(sz: int = 96) -> Image.Image:
    img = Image.new("L", (sz, sz), 0)
    px = img.load()
    for y in range(sz):
        dy = (y + 0.5) / sz * 2.0 - 1.0
        for x in range(sz):
            dx = (x + 0.5) / sz * 2.0 - 1.0
            r = math.sqrt(dx * dx + dy * dy)
            if r >= 1.0:
                v = 0.0
            else:
                c = math.cos(r * math.pi * 0.5)
                v = c * c
            px[x, y] = int(round(255 * v))
    return img

@lru_cache(maxsize=96)
def blob_mask(size: int, peak: int = 200, power: float = 2.0) -> Image.Image:
    size = max(8, int(size))
    g = _radial_base().resize((size, size), Image.BICUBIC)
    lut = [int(min(255, peak * ((v / 255.0) ** power))) for v in range(256)]
    return g.point(lut)

@lru_cache(maxsize=64)
def blob_sprite(color: tuple, size: int, peak: int = 170, power: float = 2.2) -> Image.Image:
    size = max(8, int(size))
    m = blob_mask(size, peak, power)
    sprite = Image.new("RGBA", (size, size), tuple(color[:3]) + (0,))
    sprite.putalpha(m)
    return sprite

@lru_cache(maxsize=32)
def liquid_band(w: int, h: int) -> Image.Image:
    w, h = max(1, int(w)), max(1, int(h))
    return vertical_gradient(w, h, 0, 255, mode="L").point(lambda v: 0 if v < 118 else int((v - 118) / 137.0 * 255))

def paste_glow(scene: Image.Image, cx: float, cy: float, size: int, color: tuple, alpha: float = 1.0) -> None:
    size = max(8, int(size))
    if alpha <= 0.01:
        return
    peak = int(max(0, min(255, 150 * alpha)))
    m = blob_mask(size, peak, 2.4)
    scene.paste(tuple(color[:3]), (int(cx - size / 2), int(cy - size / 2)), m)

@lru_cache(maxsize=128)
def shadow_mask(w: int, h: int, r: int, blur: int, alpha: int) -> tuple:
    pad = int(blur) * 2 + 2
    canvas = Image.new("L", (w + pad * 2, h + pad * 2), 0)
    ImageDraw.Draw(canvas).rounded_rectangle(
        [pad, pad, pad + w - 1, pad + h - 1], radius=max(0, min(r, min(w, h) // 2)), fill=alpha
    )
    canvas = canvas.filter(ImageFilter.GaussianBlur(blur))
    return canvas, pad

@lru_cache(maxsize=128)
def halo_mask(w: int, h: int, r: int, blur: int, alpha: int) -> tuple:
    pad = int(blur) * 2 + 4
    canvas = Image.new("L", (w + pad * 2, h + pad * 2), 0)
    ImageDraw.Draw(canvas).rounded_rectangle(
        [pad, pad, pad + w - 1, pad + h - 1], radius=max(0, min(r, min(w, h) // 2)), fill=alpha
    )
    canvas = canvas.filter(ImageFilter.GaussianBlur(blur))
    return canvas, pad

def paste_halo(scene: Image.Image, x: int, y: int, w: int, h: int, r: int, color: tuple, blur: int, alpha: int) -> None:
    if alpha <= 2:
        return
    mask, pad = halo_mask(int(w), int(h), int(r), int(blur), int(min(255, alpha)))
    scene.paste(tuple(color[:3]), (int(x - pad), int(y - pad)), mask)

_STYLES = {
    "panel": dict(top=(255, 255, 255, 244), bottom=(252, 252, 254, 232), rim=(156, 160, 170), rim_top=46, rim_bot=18),
    "panel_soft": dict(top=(255, 255, 255, 214), bottom=(250, 251, 253, 188), rim=(156, 160, 170), rim_top=34, rim_bot=14),
    "row": dict(top=(255, 255, 255, 168), bottom=(244, 246, 249, 130), rim=(150, 154, 164), rim_top=40, rim_bot=16),
    "row_hov": dict(top=(255, 255, 255, 244), bottom=(247, 248, 251, 228), rim=(104, 108, 120), rim_top=68, rim_bot=28),
    "row_sel": dict(top=(42, 43, 49, 244), bottom=(17, 18, 22, 246), rim=(255, 255, 255), rim_top=108, rim_bot=36),
    "row_sel_hov": dict(top=(58, 59, 66, 246), bottom=(26, 27, 32, 248), rim=(255, 255, 255), rim_top=132, rim_bot=52),
    "chip": dict(top=(255, 255, 255, 216), bottom=(243, 245, 248, 184), rim=(148, 152, 162), rim_top=50, rim_bot=20),
    "chip_hov": dict(top=(255, 255, 255, 252), bottom=(247, 248, 251, 236), rim=(96, 100, 112), rim_top=86, rim_bot=34),
    "pill": dict(top=(242, 243, 247, 236), bottom=(225, 228, 235, 232), rim=(255, 255, 255), rim_top=255, rim_bot=96),
    "pill_focus": dict(top=(246, 247, 250, 240), bottom=(228, 231, 238, 236), rim=(255, 255, 255), rim_top=255, rim_bot=168),
    "ghost": dict(top=(255, 255, 255, 204), bottom=(241, 243, 247, 180), rim=(136, 140, 152), rim_top=66, rim_bot=28),
    "ghost_hov": dict(top=(255, 255, 255, 252), bottom=(247, 248, 251, 242), rim=(78, 82, 94), rim_top=96, rim_bot=42),
    "modal": dict(top=(255, 255, 255, 253), bottom=(246, 247, 250, 252), rim=(150, 154, 164), rim_top=90, rim_bot=38),
    "pop": dict(top=(255, 255, 255, 253), bottom=(247, 248, 251, 252), rim=(150, 154, 164), rim_top=88, rim_bot=36),
    "toast": dict(top=(255, 255, 255, 250), bottom=(249, 250, 252, 246), rim=(44, 46, 54), rim_top=118, rim_bot=40),
}

@lru_cache(maxsize=192)
def glass_chrome(w: int, h: int, r: int, style: str) -> tuple:
    w, h = max(1, int(w)), max(1, int(h))
    r = max(0, min(int(r), min(w, h) // 2))
    cfg = _STYLES.get(style, _STYLES["panel"])
    mask = round_mask(w, h, r)

    top = cfg["top"]
    bottom = cfg["bottom"]
    grad_rgb = vertical_gradient(w, h, top[:3], bottom[:3])
    grad_a = vertical_gradient(w, h, top[3], bottom[3], mode="L")
    grad_a = ImageChops.multiply(grad_a, mask)
    tint = grad_rgb.convert("RGBA")
    tint.putalpha(grad_a)

    rim_a = ring_mask(w, h, r, max(1, int(round(1.0 * _SCALE))))
    vgrad = vertical_gradient(w, h, cfg["rim_top"], cfg["rim_bot"], mode="L")
    ra = ImageChops.multiply(rim_a, vgrad)
    rim_layer = Image.new("RGBA", (w, h), tuple(cfg["rim"]) + (0,))
    rim_layer.putalpha(ra)
    tint = Image.alpha_composite(tint, rim_layer)
    return mask, tint

def draw_glass(
    scene: Image.Image,
    frosted: Image.Image,
    x: int,
    y: int,
    w: int,
    h: int,
    r: int,
    style: str = "panel",
    shadow: bool = True,
    shadow_blur: int | None = None,
    shadow_alpha: int = 34,
    shadow_dy: int | None = None,
    frost: bool = True,
) -> None:
    x, y, w, h, r = int(x), int(y), int(w), int(h), max(0, int(r))
    if w <= 2 or h <= 2:
        return
    sw, sh = scene.size
    if x >= sw or y >= sh or x + w <= 0 or y + h <= 0:
        return
    cx0, cy0 = max(0, -x), max(0, -y)
    if cx0 or cy0 or x + w > sw or y + h > sh:
        nx, ny = max(0, x), max(0, y)
        nw, nh = min(sw, x + w) - nx, min(sh, y + h) - ny
        if nw <= 1 or nh <= 1:
            return
        draw_glass(scene, frosted, nx, ny, nw, nh, max(0, r - cx0), style, shadow=shadow, shadow_blur=shadow_blur, shadow_alpha=shadow_alpha, shadow_dy=shadow_dy, frost=frost)
        return

    if shadow:
        blur = int(shadow_blur if shadow_blur is not None else p(12))
        dy = int(shadow_dy if shadow_dy is not None else p(6))
        sm, pad = shadow_mask(w, h, r, blur, int(shadow_alpha))
        scene.paste((16, 18, 24), (x - pad, y - pad + dy), sm)

    mask, tint = glass_chrome(w, h, r, style)
    region = frosted.crop((x, y, x + w, y + h)) if frost else scene.crop((x, y, x + w, y + h))
    panel = Image.alpha_composite(region.convert("RGBA"), tint).convert("RGB")
    scene.paste(panel, (x, y), mask)

@lru_cache(maxsize=64)
def gradient_button(w: int, h: int, r: int, c1: tuple, c2: tuple, dark_text: bool = False) -> tuple:
    w, h = max(1, int(w)), max(1, int(h))
    r = max(0, min(int(r), min(w, h) // 2))
    base = horizontal_gradient(w, h, c1, c2).convert("RGBA")
    gloss = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    fade = vertical_gradient(w, h, 255, 0, mode="L")
    fade = ImageChops.multiply(fade, round_mask(w, h, r)).point(lambda v: int(v * 0.16))
    gloss.putalpha(fade)
    base = Image.alpha_composite(base, gloss)
    shade = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = vertical_gradient(w, h, 0, 120, mode="L")
    sd = ImageChops.multiply(sd, round_mask(w, h, r))
    shade.putalpha(sd)
    base = Image.alpha_composite(base, shade)
    rim = ring_mask(w, h, r, max(1, int(round(1.0 * _SCALE))))
    rim_layer = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    rim_layer.putalpha(rim.point(lambda v: int(v * 0.30)))
    base = Image.alpha_composite(base, rim_layer)
    mask = round_mask(w, h, r)
    return mask, base.convert("RGB")

RIM_PALETTE = [
    (0.00, (186, 190, 199)),
    (0.26, (92, 96, 108)),
    (0.52, (228, 231, 237)),
    (0.78, (122, 126, 138)),
    (1.00, (186, 190, 199)),
]

def rim_strip(length: int, phase: float, alpha: int = 255) -> Image.Image:
    length = max(2, int(length))
    strip = Image.new("RGBA", (length, 1), (0, 0, 0, 0))
    px = strip.load()
    for x in range(length):
        u = (x / float(length) + phase) % 1.0
        for i in range(len(RIM_PALETTE) - 1):
            a0, c0 = RIM_PALETTE[i]
            a1, c1 = RIM_PALETTE[i + 1]
            if a0 <= u <= a1:
                k = (u - a0) / (a1 - a0)
                col = tuple(int(c0[j] * (1 - k) + c1[j] * k) for j in range(3))
                px[x, 0] = col + (alpha,)
                break
    return strip

@lru_cache(maxsize=32)
def _rim_alpha_masks(w: int, h: int, r: int, thickness: int) -> tuple:
    ring = ring_mask(w, h, r, thickness)
    weight = vertical_gradient(w, h, 255, 150, mode="L")
    return ring, weight

def draw_flow_rim(scene: Image.Image, x: int, y: int, w: int, h: int, r: int, phase: float, strength: float = 1.0, thickness: int | None = None) -> None:
    x, y, w, h, r = int(x), int(y), int(w), int(h), int(r)
    thick = thickness if thickness is not None else max(1, int(round(1.8 * _SCALE)))
    ring, weight = _rim_alpha_masks(w, h, r, thick)
    strip = rim_strip(w, phase)
    rgb = strip.convert("RGB").resize((w, h), Image.NEAREST)
    a = ImageChops.multiply(ring, weight).point(lambda v: int(min(255, v * 1.02 * strength)))
    if a.getbbox() is None:
        return
    scene.paste(rgb, (x, y), a)

def draw_static_rim(scene: Image.Image, x: int, y: int, w: int, h: int, r: int, top_color: tuple, bottom_color: tuple, top_a: int = 210, bottom_a: int = 70, thickness: int | None = None) -> None:
    thick = thickness if thickness is not None else max(1, int(round(1.3 * _SCALE)))
    w, h, r = max(1, int(w)), max(1, int(h)), int(r)
    ring = ring_mask(w, h, r, thick)
    top = vertical_gradient(w, h, top_color[:3], bottom_color[:3])
    a = ImageChops.multiply(ring, vertical_gradient(w, h, top_a, bottom_a, mode="L"))
    scene.paste(top, (int(x), int(y)), a)

def draw_progress_orb(
    scene: Image.Image,
    cx: float,
    cy: float,
    radius: float,
    t: float,
    progress: float | None,
    state: str = "active",
    pop: float = 0.0,
    dim: bool = False,
) -> None:
    r = max(8, int(round(radius * (1.0 + 0.05 * pop))))
    d = r * 2
    circle = circle_mask(d)

    if state == "active":
        col_a, col_b = (30, 31, 37), (112, 116, 128)
        halo_col, ring_col = (182, 186, 195), (128, 132, 142)
    elif state == "done":
        col_a, col_b = (52, 53, 60), (8, 8, 10)
        halo_col, ring_col = (150, 154, 163), (255, 255, 255)
    else:
        col_a, col_b = (150, 153, 162), (92, 95, 105)
        halo_col, ring_col = (182, 186, 195), (118, 122, 132)

    gsize = d + int(r * 1.25)
    glow_mask = blob_mask(gsize, 92 if state == "active" else 108, 2.15)
    scene.paste(halo_col, (int(cx - gsize / 2), int(cy - gsize / 2)), glow_mask)

    base = vertical_gradient(d, d, (252, 252, 254), (228, 231, 237)).convert("RGBA")
    base.putalpha(ImageChops.multiply(vertical_gradient(d, d, 252, 244, mode="L"), circle))
    disc = base

    liquid = Image.new("RGBA", (d, d), (0, 0, 0, 0))
    ld = ImageDraw.Draw(liquid)
    if state == "active":
        if progress is None:
            level = 0.44 + 0.07 * math.sin(t * 1.7)
        else:
            level = 0.14 + 0.74 * max(0.0, min(1.0, progress))
        y_base = d - d * level
        waves = [
            (0.048, 0.0, 2.1, 236, col_a),
            (0.030, 1.7, 1.5, 150, col_b),
        ]
        step = max(2, d // 72)
        crest = []
        for amp, phase, speed, alpha, col in waves:
            pts = []
            for xx in range(0, d + step, step):
                yy = y_base + math.sin(xx / d * math.pi * 2.6 + t * speed + phase) * amp * d
                pts.append((xx, yy))
                if not crest:
                    crest = list(pts)
            pts += [(d, d), (0, d)]
            ld.polygon(pts, fill=tuple(col) + (alpha,))
        if crest:
            ld.line(crest, fill=(236, 238, 243, 190), width=max(2, int(d * 0.020)), joint="curve")
    elif state == "done":
        grad = vertical_gradient(d, d, col_a, col_b).convert("RGBA")
        ga = vertical_gradient(d, d, 250, 232, mode="L")
        grad.putalpha(ImageChops.multiply(ga, circle))
        liquid = grad
    else:
        y_base = d * 0.80
        pts = [(0, y_base)]
        for xx in range(0, d + 4, max(2, d // 48)):
            pts.append((xx, y_base + math.sin(xx / d * math.pi * 2.2 + t * 0.8) * 0.02 * d))
        pts += [(d, d), (0, d)]
        ld.polygon(pts, fill=(104, 107, 117, 225))

    if state != "done":
        la = ImageChops.multiply(liquid.getchannel("A"), circle)
        liquid.putalpha(la)
    disc = Image.alpha_composite(disc, liquid)

    hl = Image.new("RGBA", (d, d), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl)
    inset = int(d * 0.10)
    hd.arc([inset, inset, d - inset, d - inset], start=196, end=292, fill=(255, 255, 255, 190), width=max(2, int(r * 0.04)))
    hl.putalpha(ImageChops.multiply(hl.getchannel("A"), circle))
    disc = Image.alpha_composite(disc, hl)

    rim = ring_mask(d, d, d // 2, max(2, int(round(1.8 * _SCALE))))
    rim_rgba = Image.new("RGBA", (d, d), ring_col + (0,))
    rim_rgba.putalpha(rim.point(lambda v: int(v * (0.62 if state == "done" else 0.55))))
    disc = Image.alpha_composite(disc, rim_rgba)

    scene.paste(disc.convert("RGB"), (int(cx - d / 2), int(cy - d / 2)), disc.getchannel("A"))

    sd = ImageDraw.Draw(scene)
    ink = (24, 25, 30)
    if state == "done":
        tick_w = max(4, int(r * 0.13))
        pts = [
            (cx - r * 0.34, cy + r * 0.02),
            (cx - r * 0.08, cy + r * 0.26),
            (cx + r * 0.38, cy - r * 0.24),
        ]
        sd.line(pts, fill=(255, 255, 255), width=tick_w, joint="curve")
        for px_, py_ in pts:
            rr = tick_w / 2.0
            sd.ellipse([px_ - rr, py_ - rr, px_ + rr, py_ + rr], fill=(255, 255, 255))
    elif state == "error":
        f = font("bold", int(r * 0.95))
        sd.text((cx, cy + r * 0.02), "!", font=f, fill=ink, anchor="mm")
    else:
        if progress is not None:
            pct = int(round(max(0.0, min(1.0, progress)) * 100))
            f = font("bold", int(r * 0.62))
            text_fill = (255, 255, 255) if progress > 0.46 else ink
            sd.text((cx, cy - r * 0.06), f"{pct}%", font=f, fill=text_fill, anchor="mm")
        else:
            sp = int((t * 150) % 360)
            box = [cx - r * 0.42, cy - r * 0.42, cx + r * 0.42, cy + r * 0.42]
            sd.arc(box, start=0, end=360, fill=(206, 209, 217), width=max(3, int(r * 0.075)))
            sd.arc(box, start=sp, end=sp + 250, fill=ink, width=max(3, int(r * 0.075)))

class Aurora:

    BLOBS = [
        ((220, 225, 237), 1.12, 0.14, 0.20, 0.060, 0.050, 0.20, 0.15, 0.0),
        ((231, 227, 240), 1.02, 0.85, 0.17, 0.050, 0.055, 0.17, 0.19, 1.4),
        ((214, 220, 233), 0.94, 0.75, 0.88, 0.065, 0.045, 0.19, 0.15, 2.6),
        ((228, 231, 237), 0.92, 0.20, 0.84, 0.060, 0.050, 0.16, 0.18, 3.7),
        ((224, 228, 236), 0.88, 0.50, 0.50, 0.075, 0.060, 0.12, 0.14, 5.0),
    ]
    PEAK = 132

    def __init__(self, w: int, h: int) -> None:
        self.w, self.h = w, h
        self.hw, self.hh = max(64, w // 2), max(64, h // 2)
        self.base = self._make_base(self.hw, self.hh)
        self.sprites = []
        for color, rel, bx, by, ax, ay, sx, sy, ph in self.BLOBS:
            size = int(max(self.hw, self.hh) * rel)
            size = max(32, size - size % 2)
            m = blob_mask(size, self.PEAK, 1.8)
            sprite = Image.new("RGBA", (size, size), tuple(color) + (0,))
            sprite.putalpha(m)
            self.sprites.append((sprite, size, bx, by, ax, ay, sx, sy, ph))

    @staticmethod
    def _make_base(w: int, h: int) -> Image.Image:
        base = Image.new("RGB", (w, h))
        px = base.load()
        top = (252, 252, 254)
        mid = (247, 248, 251)
        bot = (250, 251, 253)
        for y in range(h):
            ky = y / max(1, h - 1)
            if ky < 0.55:
                k = ky / 0.55
                c = tuple(int(top[i] * (1 - k) + mid[i] * k) for i in range(3))
            else:
                k = (ky - 0.55) / 0.45
                c = tuple(int(mid[i] * (1 - k) + bot[i] * k) for i in range(3))
            for x in range(w):
                kx = x / max(1, w - 1)
                v = 1.0 + 0.012 * (kx - 0.5) - 0.008 * (ky - 0.5)
                px[x, y] = (
                    min(255, int(c[0] * v)),
                    min(255, int(c[1] * v)),
                    min(255, int(c[2] * v)),
                )
        return base

    def render(self, t: float) -> Image.Image:
        img = self.base.copy()
        for sprite, size, bx, by, ax, ay, sx, sy, ph in self.sprites:
            cx = (bx + ax * math.sin(t * sx + ph)) * self.hw
            cy = (by + ay * math.cos(t * sy + ph * 1.37)) * self.hh
            img.paste(sprite, (int(cx - size / 2), int(cy - size / 2)), sprite)
        return img.resize((self.w, self.h), Image.BILINEAR)
