"""The Kirinuki logo, defined once: a 9:16 crop frame (a Short being cut out) around 切
("cut", the first character of 切り抜き), in a cyan-to-cobalt gradient on a navy tile.

The 切 is drawn here as rounded strokes (not typed in a font), so it looks the same
everywhere and carries no font licence.  make_icon.py rasterises it with Pillow;
`python3 packaging/logo.py` prints the SVG used in src/kirinuki/web/index.html.

All coordinates are in a 256 x 256 box.
"""

GRAD_A, GRAD_B = "#7fe3ff", "#2f6bff"       # top-left -> bottom-right
TILE = "#0a1633"
TILE_BOX, TILE_R = (8, 8, 248, 248), 54

# crop corners of the 9:16 frame
FRAME = (72, 30, 184, 226)
ARM, FRAME_W = 34, 13

GLYPH_W = 20
GLYPH_SCALE, GLYPH_CENTER = 1.06, (129, 134)


def _quad(p0, c, p1, n=12):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0] + t * t * p1[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1] + t * t * p1[1])
            for t in (i / n for i in range(1, n + 1))]


def glyph_strokes():
    """切 as polylines (each a list of points), stroked GLYPH_W wide with round ends."""
    left_bar = [(83, 121), (116, 113)]                                          # 七: rising bar
    left_stem = [(99, 92), (99, 146)] + _quad((99, 146), (99, 162), (113, 162))
    knife_top = [(137, 98), (174, 98), (174, 150)] + _quad((174, 150), (174, 173), (157, 168))   # 刀: ㇆ + hook
    knife_sweep = [(155, 99)] + _quad((155, 99), (154, 151), (130, 175))        # 刀: falling stroke
    cx, cy = GLYPH_CENTER
    return [[(cx + (x - cx) * GLYPH_SCALE, cy + (y - cy) * GLYPH_SCALE) for x, y in st]
            for st in (left_bar, left_stem, knife_top, knife_sweep)]


def frame_strokes():
    x0, y0, x1, y1 = FRAME
    a = ARM
    return [[(x0, y0 + a), (x0, y0), (x0 + a, y0)], [(x1 - a, y0), (x1, y0), (x1, y0 + a)],
            [(x1, y1 - a), (x1, y1), (x1 - a, y1)], [(x0 + a, y1), (x0, y1), (x0, y1 - a)]]


def _d(points):
    return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in points)


def svg(tile=True, grad_id="klg", grad_a=GRAD_A, grad_b=GRAD_B, css_vars=False):
    """The logo as an SVG string.  tile=False drops the navy tile (for the page header).
    css_vars=True colours it with var(--logo-a)/var(--logo-b) so a page theme can tune it."""
    ca = "var(--logo-a)" if css_vars else grad_a
    cb = "var(--logo-b)" if css_vars else grad_b
    x0, y0, x1, y1 = FRAME
    grad = (f'<linearGradient id="{grad_id}" gradientUnits="userSpaceOnUse" x1="{x0}" y1="{y0}" x2="{x1}" y2="{y1}">'
            f'<stop offset="0" style="stop-color:{ca}"/><stop offset="1" style="stop-color:{cb}"/></linearGradient>')
    paint = f'stroke="url(#{grad_id})" fill="none" stroke-linecap="round" stroke-linejoin="round"'
    body = "".join(f'<path d="{_d(s)}"/>' for s in frame_strokes())
    glyph = "".join(f'<path d="{_d(s)}"/>' for s in glyph_strokes())
    parts = [f'<defs>{grad}</defs>']
    if tile:
        bx0, by0, bx1, by1 = TILE_BOX
        parts.append(f'<rect x="{bx0}" y="{by0}" width="{bx1 - bx0}" height="{by1 - by0}" rx="{TILE_R}" fill="{TILE}"/>')
    parts.append(f'<g {paint} stroke-width="{FRAME_W}">{body}</g>')
    parts.append(f'<g {paint} stroke-width="{GLYPH_W}">{glyph}</g>')
    vb = "0 0 256 256" if tile else f"{x0 - 8} {y0 - 8} {x1 - x0 + 16} {y1 - y0 + 16}"
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb}">' + "".join(parts) + "</svg>"


def draw(size=1024, k=4):
    """The tiled logo as a Pillow RGBA image (size x size)."""
    from PIL import Image, ImageDraw

    S = size * k
    f = S / 256

    def pts(stroke):
        return [(x * f, y * f) for x, y in stroke]

    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bx0, by0, bx1, by1 = TILE_BOX
    ImageDraw.Draw(img).rounded_rectangle([bx0 * f, by0 * f, bx1 * f, by1 * f], radius=TILE_R * f,
                                          fill=tuple(int(TILE[i:i + 2], 16) for i in (1, 3, 5)) + (255,))
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    for strokes, w in ((frame_strokes(), FRAME_W), (glyph_strokes(), GLYPH_W)):
        for s in strokes:
            p = pts(s)
            r = w * f / 2
            for q0, q1 in zip(p, p[1:]):          # each segment, with round joins and ends
                md.line([q0, q1], fill=255, width=round(w * f))
            for x, y in p:
                md.ellipse([x - r, y - r, x + r, y + r], fill=255)

    # diagonal gradient across the frame's box, like the SVG
    x0, y0, x1, y1 = (v * f for v in FRAME)
    a = tuple(int(GRAD_A[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(GRAD_B[i:i + 2], 16) for i in (1, 3, 5))
    small = Image.new("RGBA", (256, 256))
    dx, dy = x1 - x0, y1 - y0
    L = dx * dx + dy * dy
    px = small.load()
    for yy in range(256):
        for xx in range(256):
            t = ((xx * f - x0) * dx + (yy * f - y0) * dy) / L
            t = 0 if t < 0 else 1 if t > 1 else t
            px[xx, yy] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,)
    grad = small.resize((S, S), Image.BILINEAR)
    img.paste(grad, (0, 0), mask)
    return img.resize((size, size), Image.LANCZOS)


if __name__ == "__main__":
    print(svg())
