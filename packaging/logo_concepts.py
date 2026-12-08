"""Draw Kirinuki logo concepts as SVG files (one per concept, plus a contact sheet).

    python3 packaging/logo_concepts.py            -> output/logo-concepts/*.svg
"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output", "logo-concepts")

PALETTES = {
    "blue": ("#7fe3ff", "#2f6bff", "#0a1633"),     # light, deep, tile background
    "orange": ("#ffb02e", "#ff3d6e", "#14101a"),
}


def defs(p, uid):
    a, b, _ = PALETTES[p]
    return (f'<linearGradient id="g{uid}" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient>')


def tile(p, inner, uid, extra_defs=""):
    bg = PALETTES[p][2]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">'
            f'<defs>{defs(p, uid)}{extra_defs}</defs>'
            f'<rect x="8" y="8" width="240" height="240" rx="54" fill="{bg}"/>{inner}</svg>')


# A. Slice: a 9:16 clip with a play button, sliced on the diagonal and pulled apart.
def slice_(p, u):
    shape = (f'<rect x="80" y="30" width="96" height="196" rx="18" fill="url(#g{u})"/>'
             f'<path d="M114 98 L154 128 L114 158 Z" fill="#fff"/>')
    cd = (f'<clipPath id="top{u}"><polygon points="0,0 256,0 256,96 0,176"/></clipPath>'
          f'<clipPath id="bot{u}"><polygon points="0,186 256,106 256,256 0,256"/></clipPath>')
    inner = (f'<g clip-path="url(#top{u})" transform="translate(-7,-6)">{shape}</g>'
             f'<g clip-path="url(#bot{u})" transform="translate(7,6)">{shape}</g>')
    return tile(p, inner, u, cd)


# B. Kanji: 切 ("cut"), the first character of 切り抜き.
def kanji(p, u):
    inner = (f'<rect x="40" y="40" width="176" height="176" rx="40" fill="url(#g{u})"/>'
             f'<text x="128" y="174" text-anchor="middle" font-size="132" fill="#fff" '
             f'font-family="Hiragino Sans, Hiragino Kaku Gothic ProN, Yu Gothic, sans-serif" font-weight="800">切</text>')
    return tile(p, inner, u)


# C. Crop marks: the corners of a 9:16 frame around a play button -- "cut out a clip".
def crop(p, u):
    s = f'stroke="url(#g{u})" stroke-width="16" stroke-linecap="round" stroke-linejoin="round" fill="none"'
    inner = (f'<path d="M78 74 V40 H112 M144 40 H178 V74 M178 182 V216 H144 M112 216 H78 V182" {s}/>'
             f'<path d="M110 92 L164 128 L110 164 Z" fill="url(#g{u})"/>')
    return tile(p, inner, u)


# D. Drop: beat bars in a 9:16 frame, the tallest one (the drop) cut by a slash.
def drop(p, u):
    bars = [(86, 70), (108, 100), (130, 150), (152, 90), (174, 60)]
    b = "".join(f'<rect x="{x - 8}" y="{128 - h / 2}" width="16" height="{h}" rx="8" fill="url(#g{u})"/>' for x, h in bars)
    frame = f'<rect x="64" y="28" width="128" height="200" rx="22" fill="none" stroke="url(#g{u})" stroke-width="8"/>'
    cd = (f'<clipPath id="top{u}"><polygon points="0,0 256,0 256,82 0,166"/></clipPath>'
          f'<clipPath id="bot{u}"><polygon points="0,178 256,94 256,256 0,256"/></clipPath>')
    inner = (frame + f'<g clip-path="url(#top{u})" transform="translate(-5,-5)">{b}</g>'
             f'<g clip-path="url(#bot{u})" transform="translate(5,5)">{b}</g>')
    return tile(p, inner, u, cd)


# E. K monogram: a K whose arms are a play button sliced off the stem.
def monogram(p, u):
    inner = (f'<rect x="62" y="44" width="34" height="168" rx="10" fill="url(#g{u})"/>'
             f'<path d="M110 128 L194 48 L194 96 L150 128 L194 160 L194 208 Z" fill="url(#g{u})"/>'
)
    return tile(p, inner, u)


# F. Scissors play: a play triangle made of two blades with a pivot -- scissors and play at once.
def blades(p, u):
    inner = (f'<path d="M72 48 L196 128 L150 128 Z" fill="url(#g{u})"/>'
             f'<path d="M72 208 L196 128 L150 128 Z" fill="url(#g{u})" opacity=".75"/>'
             f'<circle cx="150" cy="128" r="11" fill="#fff"/>'
             f'<circle cx="72" cy="48" r="22" fill="none" stroke="url(#g{u})" stroke-width="12"/>'
             f'<circle cx="72" cy="208" r="22" fill="none" stroke="url(#g{u})" stroke-width="12" opacity=".75"/>')
    return tile(p, inner, u)


CONCEPTS = [("A", "Slice", slice_), ("B", "Kanji", kanji), ("C", "Crop", crop),
            ("D", "Drop", drop), ("E", "K monogram", monogram), ("F", "Blades", blades)]


# ---- fusions of B (kanji) and C (crop marks): 切 framed like a clip being cut out
KANJI_FONT = 'font-family="Hiragino Sans, Hiragino Kaku Gothic ProN, Yu Gothic, sans-serif" font-weight="800"'


def corners(x0, y0, x1, y1, arm, paint, width):
    return (f'<path d="M{x0} {y0 + arm} V{y0} H{x0 + arm} M{x1 - arm} {y0} H{x1} V{y0 + arm} '
            f'M{x1} {y1 - arm} V{y1} H{x1 - arm} M{x0 + arm} {y1} H{x0} V{y1 - arm}" '
            f'stroke="{paint}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round" fill="none"/>')


def kanji_text(x, y, size, paint):
    return f'<text x="{x}" y="{y}" text-anchor="middle" font-size="{size}" fill="{paint}" {KANJI_FONT}>切</text>'


# G1. Framed: gradient crop corners around a white 切.
def framed(p, u):
    return tile(p, corners(40, 40, 216, 216, 38, f"url(#g{u})", 14) + kanji_text(128, 163, 98, "#fff"), u)


# G2. Solid: gradient tile, white crop corners and 切.
def solid(p, u):
    a, b, _ = PALETTES[p]
    inner = (f'<rect x="8" y="8" width="240" height="240" rx="54" fill="url(#g{u})"/>'
             + corners(44, 44, 212, 212, 36, "#fff", 13) + kanji_text(128, 162, 94, "#fff"))
    return tile(p, inner, u)


# G3. Tall: a 9:16 crop frame (a Short) with a gradient 切 inside.
def tall(p, u):
    return tile(p, corners(72, 30, 184, 226, 34, f"url(#g{u})", 13) + kanji_text(128, 164, 100, f"url(#g{u})"), u)


# G4. Cut: like G1, but the 切 itself is sliced on the diagonal (borrows A's cut).
def cut(p, u):
    k = kanji_text(128, 163, 98, "#fff")
    cd = (f'<clipPath id="top{u}"><polygon points="0,0 256,0 256,90 0,158"/></clipPath>'
          f'<clipPath id="bot{u}"><polygon points="0,168 256,100 256,256 0,256"/></clipPath>')
    inner = (corners(40, 40, 216, 216, 38, f"url(#g{u})", 14)
             + f'<g clip-path="url(#top{u})" transform="translate(-7,-5)">{k}</g>'
             + f'<g clip-path="url(#bot{u})" transform="translate(7,5)">{k}</g>')
    return tile(p, inner, u, cd)


FUSIONS = [("G1", "Framed", framed), ("G2", "Solid", solid), ("G3", "Tall", tall), ("G4", "Cut", cut)]


def strip_svg(svg):
    return svg.split(">", 1)[1].rsplit("</svg>", 1)[0]


def sheet(concepts, name):
    cells = []
    rows = (len(concepts) + 1) // 2
    for i, (letter, label, fn) in enumerate(concepts):
        col, row = i % 2, i // 2
        x, y = 50 + col * 480, 40 + row * 320
        for j, pal in enumerate(("blue", "orange")):
            uid = f"{letter}{pal}"
            svg = fn(pal, uid)
            with open(os.path.join(OUT, f"{letter}-{label.lower().replace(' ', '-')}-{pal}.svg"), "w") as fh:
                fh.write(svg)
            cells.append(f'<g transform="translate({x + j * 190},{y}) scale(.7)">{strip_svg(svg)}</g>')
        # Dock / taskbar sizes: 32 and 16 px
        cells.append(f'<g transform="translate({x + 320},{y + 198}) scale(.125)">{strip_svg(fn("blue", letter + "s"))}</g>')
        cells.append(f'<g transform="translate({x + 360},{y + 206}) scale(.0625)">{strip_svg(fn("blue", letter + "t"))}</g>')
        cells.append(f'<text x="{x}" y="{y + 222}" font-family="Helvetica Neue, Arial" font-size="22" '
                     f'font-weight="700" fill="#e8eefc">{letter}. {label}</text>')
    h = max(980, 40 + rows * 320 + 20)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 {h}" width="980" height="{h}">'
           f'<rect width="980" height="{h}" fill="#121826"/>' + "".join(cells) + "</svg>")
    path = os.path.join(OUT, name)
    with open(path, "w") as fh:
        fh.write(svg)
    return path


def main():
    os.makedirs(OUT, exist_ok=True)
    sheet(CONCEPTS, "sheet.svg")
    sheet(FUSIONS, "fusion-sheet.svg")
    print(OUT)


if __name__ == "__main__":
    main()
