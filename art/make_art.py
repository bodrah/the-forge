"""Draw every picture The Forge ships, as SVG, from code.

All art here is original and made by this script. It is released under
CC0 1.0 (public domain): use it for anything, also commercial work, with no
credit needed. See art/CREDITS.md.

    python art/make_art.py          writes art/svg/*.svg and art/jobs.json
    godot --headless --path art/render -s render_art.gd
                                    turns them into the PNG / WebP files the
                                    web UI, the desktop app and the Android app use

The rendered files are committed, so you only need this to change the art.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
SVG_DIR = HERE / "svg"

# ── palette (matches the web theme) ──────────────────────────────────────
BG0 = "#0b0714"
BG1 = "#1c1233"
BG2 = "#2a1a4a"
VIOLET = "#8b5cf6"
VIOLET_D = "#5b3a9e"
VIOLET_L = "#c4a8ff"
BONE = "#e8e2d0"
GREEN = "#9ae62b"
EMBER = "#ff7a2f"
GOLD = "#ffc94a"
RED = "#ff4d5e"
STEEL = "#4a4560"
STEEL_L = "#8a83a6"
STEEL_D = "#2b2738"
INK = "#140c22"


# ── helpers ───────────────────────────────────────────────────────────────
def svg(w: int, h: int, body: str, defs: str = "", bg: str | None = None, radius: int = 0) -> str:
    back = ""
    if bg:
        back = f'<rect x="0" y="0" width="{w}" height="{h}" rx="{radius}" fill="{bg}"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
        f"<defs>{STD_DEFS}{defs}</defs>{back}{body}</svg>"
    )


STD_DEFS = f"""
<linearGradient id="flame" x1="0" y1="1" x2="0" y2="0">
  <stop offset="0" stop-color="{EMBER}"/><stop offset="0.55" stop-color="{GOLD}"/><stop offset="1" stop-color="#fff3c4"/>
</linearGradient>
<linearGradient id="flameV" x1="0" y1="1" x2="0" y2="0">
  <stop offset="0" stop-color="{VIOLET_D}"/><stop offset="0.6" stop-color="{VIOLET}"/><stop offset="1" stop-color="{VIOLET_L}"/>
</linearGradient>
<linearGradient id="steel" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="{STEEL_L}"/><stop offset="0.45" stop-color="{STEEL}"/><stop offset="1" stop-color="{STEEL_D}"/>
</linearGradient>
<linearGradient id="bone" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#fffaf0"/><stop offset="1" stop-color="#c9c0a8"/>
</linearGradient>
<linearGradient id="gold" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="#ffe28a"/><stop offset="1" stop-color="#d9902a"/>
</linearGradient>
<linearGradient id="bgv" x1="0" y1="0" x2="0" y2="1">
  <stop offset="0" stop-color="{BG2}"/><stop offset="1" stop-color="{BG0}"/>
</linearGradient>
<radialGradient id="glowEmber" cx="0.5" cy="0.5" r="0.5">
  <stop offset="0" stop-color="{GOLD}" stop-opacity="0.85"/><stop offset="0.45" stop-color="{EMBER}" stop-opacity="0.35"/><stop offset="1" stop-color="{EMBER}" stop-opacity="0"/>
</radialGradient>
<radialGradient id="glowViolet" cx="0.5" cy="0.5" r="0.5">
  <stop offset="0" stop-color="{VIOLET_L}" stop-opacity="0.7"/><stop offset="0.5" stop-color="{VIOLET}" stop-opacity="0.25"/><stop offset="1" stop-color="{VIOLET}" stop-opacity="0"/>
</radialGradient>
<radialGradient id="glowGreen" cx="0.5" cy="0.5" r="0.5">
  <stop offset="0" stop-color="{GREEN}" stop-opacity="0.75"/><stop offset="0.5" stop-color="{GREEN}" stop-opacity="0.2"/><stop offset="1" stop-color="{GREEN}" stop-opacity="0"/>
</radialGradient>
<radialGradient id="orb" cx="0.38" cy="0.32" r="0.75">
  <stop offset="0" stop-color="#f3ecff"/><stop offset="0.25" stop-color="{VIOLET_L}"/><stop offset="0.7" stop-color="{VIOLET}"/><stop offset="1" stop-color="{VIOLET_D}"/>
</radialGradient>
"""


def g(body: str, tx: float = 0, ty: float = 0, s: float = 1, rot: float = 0) -> str:
    t = f"translate({tx:.2f} {ty:.2f})"
    if rot:
        t += f" rotate({rot:.2f})"
    if s != 1:
        t += f" scale({s:.4f})"
    return f'<g transform="{t}">{body}</g>'


def glow(cx, cy, r, kind="glowEmber"):
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#{kind})"/>'


def sparkle(cx, cy, r, fill=GOLD, op=1.0):
    k = r * 0.22
    d = (f"M{cx},{cy - r} Q{cx + k},{cy - k} {cx + r},{cy} Q{cx + k},{cy + k} {cx},{cy + r} "
         f"Q{cx - k},{cy + k} {cx - r},{cy} Q{cx - k},{cy - k} {cx},{cy - r} Z")
    return f'<path d="{d}" fill="{fill}" opacity="{op}"/>'


def ember_dot(cx, cy, r, fill=GOLD, op=0.9):
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" opacity="{op}"/>'


# A flame in a 200 x 260 box, base centred at (100, 250).
FLAME_D = ("M100,8 C118,52 168,86 176,146 C184,206 146,252 100,252 "
           "C54,252 16,214 22,160 C26,122 48,98 62,74 C66,104 78,118 92,124 "
           "C84,86 86,44 100,8 Z")
FLAME_IN_D = ("M100,96 C110,126 140,150 142,186 C144,222 124,244 100,244 "
              "C76,244 58,224 60,196 C62,172 78,160 86,142 C90,160 96,168 104,170 "
              "C98,148 94,122 100,96 Z")


def flame(x, y, s=1.0, outer="url(#flame)", inner="#fff6d8", inner_op=0.85):
    return g(f'<path d="{FLAME_D}" fill="{outer}"/>'
             f'<path d="{FLAME_IN_D}" fill="{inner}" opacity="{inner_op}"/>', x, y, s)


# An anvil in a 240 x 140 box.
ANVIL_D = ("M8,22 C40,24 64,16 84,8 L228,8 L228,44 L196,44 "
           "C176,50 166,62 164,84 L180,110 L198,110 L198,134 L54,134 "
           "L54,110 L72,110 L86,84 C84,64 74,52 56,48 C34,44 16,36 8,22 Z")


def anvil(x, y, s=1.0, fill="url(#steel)", edge=STEEL_L):
    return g(f'<path d="{ANVIL_D}" fill="{fill}"/>'
             f'<path d="M84,8 L228,8 L228,16 L84,16 Z" fill="{edge}" opacity="0.9"/>', x, y, s)


def hammer(x, y, s=1.0, rot=0):
    body = (f'<rect x="-8" y="0" width="16" height="150" rx="6" fill="#7a4a2a"/>'
            f'<rect x="-8" y="0" width="5" height="150" rx="2" fill="#a06a40" opacity="0.7"/>'
            f'<rect x="-46" y="-34" width="92" height="44" rx="8" fill="url(#steel)"/>'
            f'<rect x="-46" y="-34" width="92" height="9" rx="4" fill="{STEEL_L}"/>')
    return g(body, x, y, s, rot)


# ── the mascot: a small flame spirit ──────────────────────────────────────
def mascot(mood: str = "idle", tint: str = "url(#flame)") -> str:
    """Mascot in a 512 x 512 box."""
    parts = [glow(256, 300, 230, "glowEmber" if tint == "url(#flame)" else "glowViolet")]
    # body: a round flame
    body_d = ("M256,58 C282,116 360,150 372,236 C388,350 330,432 256,432 "
              "C182,432 124,350 140,252 C148,206 176,176 196,140 C202,184 222,204 240,210 "
              "C226,160 232,108 256,58 Z")
    if mood == "empty":
        body_d = ("M256,150 C274,190 330,214 338,272 C350,352 308,420 256,420 "
                  "C204,420 162,352 172,290 C178,256 196,236 210,210 C214,240 228,256 240,260 "
                  "C232,226 236,186 256,150 Z")
    parts.append(f'<path d="{body_d}" fill="{tint}"/>')
    parts.append('<ellipse cx="256" cy="352" rx="78" ry="62" fill="#fff6d8" opacity="0.35"/>')
    ey = 300 if mood != "empty" else 318
    # eyes
    if mood in ("laugh",):
        for ex in (214, 298):
            parts.append(f'<path d="M{ex - 22},{ey + 6} Q{ex},{ey - 22} {ex + 22},{ey + 6}" '
                         f'stroke="{INK}" stroke-width="10" fill="none" stroke-linecap="round"/>')
    elif mood == "empty":
        for ex in (220, 292):
            parts.append(f'<path d="M{ex - 18},{ey} Q{ex},{ey + 12} {ex + 18},{ey}" '
                         f'stroke="{INK}" stroke-width="9" fill="none" stroke-linecap="round"/>')
    elif mood == "fail":
        for ex in (214, 298):
            parts.append(f'<ellipse cx="{ex}" cy="{ey}" rx="20" ry="24" fill="{INK}"/>'
                         f'<circle cx="{ex - 6}" cy="{ey - 8}" r="6" fill="#fff"/>')
        parts.append(f'<path d="M190,{ey - 32} L236,{ey - 48}" stroke="{INK}" stroke-width="9" stroke-linecap="round"/>'
                     f'<path d="M322,{ey - 32} L276,{ey - 48}" stroke="{INK}" stroke-width="9" stroke-linecap="round"/>'
                     f'<path d="M318,{ey + 18} C312,{ey + 34} 312,{ey + 44} 320,{ey + 50} C328,{ey + 44} 328,{ey + 34} 318,{ey + 18} Z" fill="#7cc8ff"/>')
    else:
        for ex in (214, 298):
            parts.append(f'<ellipse cx="{ex}" cy="{ey}" rx="22" ry="28" fill="{INK}"/>'
                         f'<circle cx="{ex - 7}" cy="{ey - 10}" r="8" fill="#fff"/>'
                         f'<circle cx="{ex + 7}" cy="{ey + 8}" r="3.5" fill="#fff" opacity="0.8"/>')
    # cheeks
    if mood not in ("fail",):
        parts.append(f'<ellipse cx="184" cy="{ey + 38}" rx="18" ry="10" fill="{RED}" opacity="0.45"/>'
                     f'<ellipse cx="328" cy="{ey + 38}" rx="18" ry="10" fill="{RED}" opacity="0.45"/>')
    # mouth
    my = ey + 46
    if mood == "laugh":
        parts.append(f'<path d="M222,{my - 6} Q256,{my + 46} 290,{my - 6} Z" fill="{INK}"/>'
                     f'<path d="M238,{my + 14} Q256,{my + 30} 274,{my + 14} Z" fill="{RED}"/>')
    elif mood == "fail":
        parts.append(f'<path d="M232,{my + 10} Q256,{my - 10} 280,{my + 10}" stroke="{INK}" '
                     f'stroke-width="9" fill="none" stroke-linecap="round"/>')
    elif mood == "empty":
        parts.append(f'<ellipse cx="256" cy="{my - 4}" rx="9" ry="7" fill="{INK}"/>')
    else:
        parts.append(f'<path d="M236,{my - 4} Q256,{my + 16} 276,{my - 4}" stroke="{INK}" '
                     f'stroke-width="9" fill="none" stroke-linecap="round"/>')
    # extras
    if mood == "working":
        parts.append(hammer(424, 178, 0.75, 40))
        for (x, y, r) in ((440, 130, 16), (470, 196, 10), (414, 96, 8), (96, 170, 10)):
            parts.append(sparkle(x, y, r))
    if mood == "laugh":
        for (x, y, r) in ((96, 140, 16), (420, 120, 20), (450, 220, 10), (70, 240, 9)):
            parts.append(sparkle(x, y, r))
    if mood == "empty":
        for (zx, zy, zs, op) in ((350, 120, 48, 0.9), (398, 76, 34, 0.7), (432, 44, 24, 0.5)):
            parts.append(f'<path d="M{zx},{zy} L{zx + zs},{zy} L{zx},{zy + zs} L{zx + zs},{zy + zs}" '
                         f'stroke="{VIOLET_L}" stroke-width="{zs * 0.2:.1f}" fill="none" '
                         f'stroke-linecap="round" stroke-linejoin="round" opacity="{op}"/>')
    if mood == "fail":
        parts.append(f'<circle cx="372" cy="120" r="30" fill="{STEEL_L}" opacity="0.5"/>'
                     f'<circle cx="404" cy="86" r="22" fill="{STEEL_L}" opacity="0.4"/>'
                     f'<circle cx="430" cy="58" r="14" fill="{STEEL_L}" opacity="0.3"/>')
    if mood == "idle":
        for (x, y, r) in ((110, 150, 9), (404, 140, 12), (430, 260, 7)):
            parts.append(ember_dot(x, y, r))
    return "".join(parts)


def mascot_loading() -> str:
    parts = [mascot("idle")]
    n = 10
    for i in range(n):
        a = -math.pi / 2 + i * 2 * math.pi / n
        x = 256 + 222 * math.cos(a)
        y = 270 + 222 * math.sin(a)
        op = 0.25 + 0.75 * (i / (n - 1))
        parts.append(ember_dot(round(x, 1), round(y, 1), 7 + 9 * (i / (n - 1)), GOLD, round(op, 2)))
    return "".join(parts)


def mascot_offline() -> str:
    parts = [mascot("empty", "url(#flameV)")]
    # unplugged cable
    parts.append(f'<path d="M60,470 C120,470 140,420 190,436" stroke="{STEEL_L}" stroke-width="14" fill="none" stroke-linecap="round"/>'
                 f'<rect x="184" y="418" width="44" height="36" rx="6" fill="url(#steel)"/>'
                 f'<rect x="226" y="424" width="18" height="7" fill="{STEEL_L}"/><rect x="226" y="441" width="18" height="7" fill="{STEEL_L}"/>'
                 f'<path d="M452,470 C400,470 380,430 334,440" stroke="{STEEL_L}" stroke-width="14" fill="none" stroke-linecap="round"/>'
                 f'<rect x="290" y="422" width="44" height="36" rx="6" fill="url(#steel)"/>'
                 f'<path d="M262,404 L276,430 L262,430 L272,458" stroke="{GOLD}" stroke-width="6" fill="none" stroke-linejoin="round"/>')
    return "".join(parts)


def banish_art() -> str:
    parts = [glow(256, 256, 240, "glowViolet")]
    for (cx, cy, r) in ((256, 270, 110), (176, 300, 80), (336, 300, 84), (216, 210, 76), (300, 206, 80), (256, 330, 90)):
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{VIOLET_L}" opacity="0.55"/>')
    for (cx, cy, r) in ((246, 262, 70), (190, 296, 46), (322, 292, 50)):
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#f3ecff" opacity="0.6"/>')
    for (x, y, r) in ((90, 120, 22), (420, 110, 26), (450, 330, 16), (70, 360, 14), (256, 70, 18), (380, 440, 12), (130, 450, 12)):
        parts.append(sparkle(x, y, r, GREEN))
    return "".join(parts)


# ── icons ────────────────────────────────────────────────────────────────
def tile(content: str, bg=True) -> str:
    """512 x 512 rounded dark tile."""
    back = (f'<rect x="16" y="16" width="480" height="480" rx="96" fill="url(#bgv)"/>'
            f'<rect x="16" y="16" width="480" height="480" rx="96" fill="none" stroke="{VIOLET_D}" stroke-width="6"/>') if bg else ""
    return back + content


def logo_mark() -> str:
    """Anvil with a flame above it, centred in 512."""
    return (glow(256, 220, 210)
            + flame(186, 40, 0.7)
            + anvil(116, 264, 1.18)
            + sparkle(118, 170, 18) + sparkle(400, 150, 14) + sparkle(396, 236, 9))


def eye_icon(closed: bool) -> str:
    if closed:
        return (glow(256, 256, 200, "glowViolet")
                + f'<path d="M86,250 Q256,380 426,250" stroke="{BONE}" stroke-width="26" fill="none" stroke-linecap="round"/>'
                + "".join(f'<path d="M{x1},{y1} L{x2},{y2}" stroke="{BONE}" stroke-width="20" stroke-linecap="round"/>'
                          for (x1, y1, x2, y2) in ((150, 300, 126, 352), (218, 324, 208, 380), (294, 324, 304, 380), (362, 300, 386, 352))))
    return (glow(256, 256, 210, "glowGreen")
            + '<path d="M60,256 Q256,70 452,256 Q256,442 60,256 Z" fill="url(#bone)"/>'
            + '<circle cx="256" cy="256" r="92" fill="url(#orb)"/>'
            + f'<circle cx="256" cy="256" r="40" fill="{INK}"/>'
            + '<circle cx="230" cy="228" r="18" fill="#fff"/>')


def lock_icon(open_: bool) -> str:
    shackle = ('<path d="M168,236 L168,170 C168,108 212,72 256,72 C300,72 344,108 344,170 L344,236" '
               f'stroke="url(#steel)" stroke-width="40" fill="none" stroke-linecap="round"/>')
    if open_:
        shackle = ('<path d="M168,236 L168,170 C168,108 212,72 256,72 C300,72 344,108 344,150" '
                   f'stroke="url(#steel)" stroke-width="40" fill="none" stroke-linecap="round" '
                   f'transform="translate(-60 -40) rotate(-14 168 236)"/>')
    body = ('<rect x="112" y="220" width="288" height="230" rx="40" fill="url(#gold)"/>'
            f'<rect x="112" y="220" width="288" height="30" rx="14" fill="#ffe9a8" opacity="0.7"/>'
            f'<circle cx="256" cy="320" r="30" fill="{INK}"/><rect x="242" y="330" width="28" height="64" rx="10" fill="{INK}"/>')
    return glow(256, 280, 220, "glowGreen" if open_ else "glowViolet") + shackle + body


def gear_icon(cx=256, cy=256, r=170, teeth=10, fill="url(#steel)", hole=True) -> str:
    pts = []
    tw = math.pi / teeth * 0.55
    for i in range(teeth):
        a = i * 2 * math.pi / teeth
        for (ang, rad) in ((a - tw, r * 0.86), (a - tw * 0.6, r), (a + tw * 0.6, r), (a + tw, r * 0.86),
                           (a + math.pi / teeth, r * 0.80)):
            pts.append(f"{cx + rad * math.cos(ang):.1f},{cy + rad * math.sin(ang):.1f}")
    d = "M" + " L".join(pts) + " Z"
    out = f'<path d="{d}" fill="{fill}"/>'
    if hole:
        fs = r * 0.0026
        out += (f'<circle cx="{cx}" cy="{cy}" r="{r * 0.42:.1f}" fill="{BG0}"/>'
                + flame(cx - 100 * fs, cy - 140 * fs, fs))
    return out


def sigil_icon() -> str:
    ring = (f'<circle cx="256" cy="256" r="200" stroke="{VIOLET}" stroke-width="14" fill="none"/>'
            f'<circle cx="256" cy="256" r="168" stroke="{VIOLET_L}" stroke-width="5" fill="none" stroke-dasharray="18 14"/>')
    tri = ('<path d="M256,96 L396,340 L116,340 Z" stroke="' + GREEN + '" stroke-width="12" fill="none" stroke-linejoin="round"/>'
           '<circle cx="256" cy="262" r="74" stroke="' + GREEN + '" stroke-width="8" fill="none" opacity="0.7"/>')
    dots = "".join(ember_dot(round(256 + 200 * math.cos(a), 1), round(256 + 200 * math.sin(a), 1), 14, GOLD)
                   for a in [i * math.pi / 3 - math.pi / 2 for i in range(6)])
    return (f'<rect x="0" y="0" width="512" height="512" fill="{BG0}"/>' + glow(256, 256, 240, "glowViolet") + ring + tri
            + flame(222, 196, 0.34) + dots)


def key_icon() -> str:
    def key(rot, col):
        body = (f'<circle cx="0" cy="0" r="58" fill="{col}"/><circle cx="0" cy="0" r="24" fill="{BG1}"/>'
                f'<rect x="40" y="-14" width="170" height="28" rx="8" fill="{col}"/>'
                f'<rect x="160" y="10" width="20" height="40" rx="4" fill="{col}"/>'
                f'<rect x="192" y="10" width="18" height="30" rx="4" fill="{col}"/>')
        return g(body, 170, 230, 1, rot)
    return (glow(256, 256, 220) + f'<circle cx="150" cy="196" r="74" stroke="{STEEL_L}" stroke-width="16" fill="none"/>'
            + key(28, "url(#gold)") + key(64, STEEL_L))


def network_icon() -> str:
    nodes = [(256, 120), (120, 330), (392, 330), (256, 290)]
    lines = "".join(f'<path d="M{a[0]},{a[1]} L{b[0]},{b[1]}" stroke="{VIOLET_L}" stroke-width="12" opacity="0.8"/>'
                    for a, b in ((nodes[0], nodes[3]), (nodes[1], nodes[3]), (nodes[2], nodes[3]), (nodes[0], nodes[1]), (nodes[0], nodes[2])))
    boxes = "".join(f'<rect x="{x - 54}" y="{y - 40}" width="108" height="80" rx="14" fill="url(#steel)"/>'
                    f'<rect x="{x - 40}" y="{y - 26}" width="80" height="44" rx="6" fill="{BG0}"/>'
                    f'<circle cx="{x + 28}" cy="{y + 30}" r="5" fill="{GREEN}"/>' for (x, y) in nodes[:3])
    hub = f'<circle cx="256" cy="290" r="30" fill="url(#orb)"/>'
    return glow(256, 260, 230, "glowViolet") + lines + boxes + hub


def book_icon() -> str:
    return (glow(256, 270, 220, "glowViolet")
            + '<path d="M96,130 C150,108 210,112 256,140 L256,420 C210,392 150,388 96,410 Z" fill="url(#bone)"/>'
            + '<path d="M416,130 C362,108 302,112 256,140 L256,420 C302,392 362,388 416,410 Z" fill="#d8cfb6"/>'
            + f'<path d="M80,140 L80,424 C140,400 210,404 256,432 C302,404 372,400 432,424 L432,140" stroke="{VIOLET_D}" stroke-width="18" fill="none"/>'
            + "".join(f'<path d="M{x1},{y} L{x2},{y - 6}" stroke="{STEEL}" stroke-width="7" stroke-linecap="round" opacity="0.6"/>'
                      for (x1, x2, y) in ((126, 222, 186), (126, 222, 226), (126, 210, 266)))
            + flame(300, 170, 0.42, "url(#flameV)", "#efe6ff"))


def orb_icon() -> str:
    return (glow(256, 240, 230, "glowViolet")
            + '<path d="M150,400 L362,400 L392,456 L120,456 Z" fill="url(#gold)"/>'
            + f'<rect x="168" y="372" width="176" height="36" rx="12" fill="{STEEL}"/>'
            + '<circle cx="256" cy="236" r="150" fill="url(#orb)"/>'
            + '<ellipse cx="206" cy="180" rx="44" ry="26" fill="#fff" opacity="0.45" transform="rotate(-30 206 180)"/>'
            + sparkle(300, 260, 30, "#ffffff", 0.9) + sparkle(250, 300, 14, "#ffffff", 0.7))


def wand_icon() -> str:
    return (glow(330, 180, 200)
            + g(f'<rect x="-14" y="0" width="28" height="300" rx="12" fill="{STEEL_D}"/>'
                f'<rect x="-14" y="0" width="28" height="44" rx="10" fill="url(#gold)"/>', 300, 160, 1, 38)
            + sparkle(330, 170, 64) + sparkle(420, 100, 22, GREEN) + sparkle(220, 110, 18, VIOLET_L)
            + sparkle(440, 260, 16) + ember_dot(380, 300, 8) + ember_dot(250, 200, 6))


def people_icon() -> str:
    def person(x, y, s, col):
        return g(f'<circle cx="0" cy="-90" r="56" fill="{col}"/>'
                 f'<path d="M-96,80 C-96,0 -50,-26 0,-26 C50,-26 96,0 96,80 Z" fill="{col}"/>', x, y, s)
    return (glow(256, 270, 220, "glowViolet") + person(340, 300, 0.95, VIOLET_D)
            + person(196, 330, 1.1, "url(#bone)"))


def chest_icon() -> str:
    return (glow(256, 260, 220)
            + '<path d="M96,220 C96,130 416,130 416,220 Z" fill="#7a4a2a"/>'
            + '<rect x="96" y="220" width="320" height="200" rx="18" fill="#8d5a32"/>'
            + f'<rect x="96" y="210" width="320" height="26" fill="{STEEL}"/>'
            + f'<rect x="96" y="380" width="320" height="22" fill="{STEEL}"/>'
            + f'<rect x="150" y="150" width="26" height="270" fill="{STEEL}"/><rect x="336" y="150" width="26" height="270" fill="{STEEL}"/>'
            + '<rect x="226" y="236" width="60" height="70" rx="10" fill="url(#gold)"/>'
            + f'<circle cx="256" cy="262" r="9" fill="{INK}"/>'
            + sparkle(256, 120, 26) + sparkle(170, 110, 12) + sparkle(346, 104, 14))


def scroll_icon() -> str:
    return (glow(256, 256, 220)
            + '<rect x="130" y="110" width="252" height="300" rx="10" fill="url(#bone)"/>'
            + f'<rect x="104" y="86" width="304" height="46" rx="23" fill="#c9b98f"/>'
            + f'<rect x="104" y="390" width="304" height="46" rx="23" fill="#c9b98f"/>'
            + "".join(f'<path d="M168,{y} L{x},{y}" stroke="{STEEL}" stroke-width="10" stroke-linecap="round" opacity="0.7"/>'
                      for (x, y) in ((344, 180), (330, 220), (344, 260), (300, 300)))
            + f'<circle cx="330" cy="350" r="36" fill="{RED}"/><circle cx="330" cy="350" r="20" fill="#b02b3a"/>')


def mountain_icon() -> str:
    return (f'<rect x="0" y="0" width="512" height="512" fill="{BG0}"/>' + glow(256, 200, 240)
            + f'<path d="M20,440 L190,170 L260,270 L330,190 L492,440 Z" fill="{VIOLET_D}"/>'
            + '<path d="M190,170 L230,234 L206,226 L184,250 L160,218 Z" fill="url(#bone)"/>'
            + '<path d="M330,190 L372,254 L344,244 L326,262 L304,232 Z" fill="url(#bone)"/>'
            + f'<path d="M20,440 L120,320 L180,380 L250,300 L360,440 Z" fill="{BG2}"/>'
            + flame(232, 70, 0.3))


def film_icon() -> str:
    holes = "".join(f'<rect x="{x}" y="{y}" width="26" height="20" rx="4" fill="{BG0}"/>'
                    for x in range(110, 400, 52) for y in (126, 366))
    return (f'<rect x="0" y="0" width="512" height="512" fill="{BG0}"/>' + glow(256, 256, 240, "glowViolet")
            + '<rect x="86" y="110" width="340" height="292" rx="22" fill="url(#steel)"/>' + holes
            + f'<rect x="112" y="160" width="288" height="192" rx="10" fill="{BG1}"/>'
            + f'<path d="M226,206 L306,256 L226,306 Z" fill="{GREEN}"/>')


def frame_icon() -> str:
    return (glow(256, 256, 230, "glowViolet")
            + '<rect x="70" y="100" width="372" height="312" rx="22" fill="url(#gold)"/>'
            + f'<rect x="100" y="130" width="312" height="252" rx="10" fill="{BG1}"/>'
            + f'<path d="M100,382 L200,262 L262,326 L322,270 L412,382 Z" fill="{VIOLET}"/>'
            + f'<circle cx="340" cy="190" r="30" fill="{GOLD}"/>')


def flask_icon() -> str:
    return (f'<rect x="0" y="0" width="512" height="512" fill="{BG0}"/>' + glow(256, 300, 220, "glowGreen")
            + f'<path d="M206,80 L306,80 L306,200 L410,400 C424,430 404,452 372,452 L140,452 C108,452 88,430 102,400 L206,200 Z" fill="{STEEL_D}" stroke="{STEEL_L}" stroke-width="12"/>'
            + f'<path d="M160,320 L352,320 L396,404 C404,422 392,436 372,436 L140,436 C120,436 108,422 116,404 Z" fill="{GREEN}" opacity="0.9"/>'
            + f'<rect x="190" y="64" width="132" height="30" rx="10" fill="{STEEL_L}"/>'
            + ember_dot(220, 380, 14, "#eaffc8") + ember_dot(290, 360, 9, "#eaffc8") + ember_dot(260, 280, 7, GREEN))


def list_icon() -> str:
    rows = "".join(f'<rect x="96" y="{y}" width="320" height="64" rx="16" fill="{c}"/>'
                   f'<circle cx="136" cy="{y + 32}" r="16" fill="{BG0}"/>'
                   for (y, c) in ((100, "url(#gold)"), (196, VIOLET), (292, VIOLET_D), (388, STEEL)))
    return f'<rect x="0" y="0" width="512" height="512" fill="{BG0}"/>' + glow(256, 256, 240, "glowViolet") + rows


def t2v_icon() -> str:
    return (glow(256, 256, 230)
            + '<rect x="56" y="150" width="190" height="44" rx="10" fill="url(#bone)"/>'
            + '<rect x="128" y="150" width="46" height="210" rx="10" fill="url(#bone)"/>'
            + '<path d="M250,250 L300,250" stroke="' + GOLD + '" stroke-width="18" stroke-linecap="round"/>'
            + '<path d="M290,226 L320,250 L290,274" stroke="' + GOLD + '" stroke-width="18" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            + '<rect x="330" y="176" width="140" height="150" rx="18" fill="url(#steel)"/>'
            + f'<path d="M378,214 L428,251 L378,288 Z" fill="{GREEN}"/>')


def vault_icon() -> str:
    spokes = "".join(f'<path d="M256,256 L{256 + 92 * math.cos(a):.1f},{256 + 92 * math.sin(a):.1f}" stroke="url(#gold)" stroke-width="18" stroke-linecap="round"/>'
                     for a in [i * math.pi / 3 for i in range(6)])
    bolts = "".join(ember_dot(round(256 + 176 * math.cos(a), 1), round(256 + 176 * math.sin(a), 1), 12, STEEL_L, 1)
                    for a in [i * math.pi / 4 for i in range(8)])
    return (glow(256, 256, 240, "glowViolet")
            + '<circle cx="256" cy="256" r="206" fill="url(#steel)"/>'
            + f'<circle cx="256" cy="256" r="150" fill="{STEEL_D}"/>' + bolts + spokes
            + '<circle cx="256" cy="256" r="38" fill="url(#gold)"/>')


def transmute_icon() -> str:
    return (f'<rect x="0" y="0" width="512" height="512" fill="{BG0}"/>' + glow(256, 256, 240, "glowGreen")
            + f'<path d="M120,200 A150,150 0 0 1 380,170" stroke="{GREEN}" stroke-width="36" fill="none" stroke-linecap="round"/>'
            + f'<path d="M340,120 L408,170 L332,214 Z" fill="{GREEN}"/>'
            + f'<path d="M392,312 A150,150 0 0 1 132,342" stroke="{VIOLET_L}" stroke-width="36" fill="none" stroke-linecap="round"/>'
            + f'<path d="M172,392 L104,342 L180,298 Z" fill="{VIOLET_L}"/>'
            + sparkle(256, 256, 54))


def grow_art() -> str:
    """Wide banner 1832 x 804: an egg hatching on an anvil, sparks rising."""
    parts = [f'<rect x="0" y="0" width="1832" height="804" fill="url(#bgv)"/>',
             glow(1300, 420, 520, "glowGreen"), glow(500, 520, 420, "glowViolet")]
    for i in range(26):
        x = 120 + (i * 137) % 1640
        y = 60 + (i * 89) % 380
        parts.append(ember_dot(x, y, 3 + i % 5, GOLD if i % 3 else GREEN, 0.5 + (i % 4) * 0.1))
    parts.append(anvil(1010, 540, 2.4))
    egg = ("M1300,190 C1400,190 1460,330 1460,430 C1460,520 1390,570 1300,570 "
           "C1210,570 1140,520 1140,430 C1140,330 1200,190 1300,190 Z")
    parts.append(f'<path d="{egg}" fill="url(#bone)"/>')
    parts.append(f'<path d="M1160,380 L1210,350 L1250,392 L1300,346 L1346,394 L1392,352 L1440,384" '
                 f'stroke="{INK}" stroke-width="12" fill="none" stroke-linejoin="round"/>')
    parts.append(f'<path d="M1160,380 L1210,350 L1250,392 L1300,346 L1346,394 L1392,352 L1440,384 '
                 f'C1420,300 1370,210 1300,210 C1230,210 1180,300 1160,380 Z" fill="{GREEN}" opacity="0.35"/>')
    for ex in (1262, 1338):
        parts.append(f'<ellipse cx="{ex}" cy="300" rx="16" ry="22" fill="{INK}"/><circle cx="{ex - 5}" cy="292" r="6" fill="#fff"/>')
    for (x, y, r) in ((1530, 200, 30), (1100, 180, 22), (1600, 420, 16), (1010, 330, 14), (1460, 110, 18)):
        parts.append(sparkle(x, y, r, GREEN))
    parts.append(g(mascot("working"), 300, 170, 1.05))
    return "".join(parts)


def hero_art(w=1216, h=832, title_side="left") -> str:
    """Forge scene. Art sits on the right so a title on the left stays clear."""
    parts = [f'<rect x="0" y="0" width="{w}" height="{h}" fill="url(#bgv)"/>']
    cx = int(w * 0.68)
    # furnace arch
    parts.append(glow(cx, int(h * 0.48), int(h * 0.62)))
    parts.append(f'<path d="M{cx - 250},{h} L{cx - 250},{int(h * 0.42)} C{cx - 250},{int(h * 0.12)} {cx + 250},{int(h * 0.12)} {cx + 250},{int(h * 0.42)} L{cx + 250},{h} Z" fill="{STEEL_D}"/>')
    parts.append(f'<path d="M{cx - 170},{h} L{cx - 170},{int(h * 0.48)} C{cx - 170},{int(h * 0.26)} {cx + 170},{int(h * 0.26)} {cx + 170},{int(h * 0.48)} L{cx + 170},{h} Z" fill="{EMBER}" opacity="0.9"/>')
    parts.append(f'<path d="M{cx - 140},{h} L{cx - 140},{int(h * 0.52)} C{cx - 140},{int(h * 0.33)} {cx + 140},{int(h * 0.33)} {cx + 140},{int(h * 0.52)} L{cx + 140},{h} Z" fill="{GOLD}" opacity="0.85"/>')
    # bricks on the arch
    for i in range(9):
        a = math.pi + i * math.pi / 8
        bx = cx + 212 * math.cos(a)
        by = int(h * 0.44) + 212 * math.sin(a) * 0.95
        parts.append(f'<rect x="{bx - 26:.0f}" y="{by - 16:.0f}" width="52" height="32" rx="6" fill="{STEEL}" '
                     f'transform="rotate({math.degrees(a) + 90:.0f} {bx:.0f} {by:.0f})"/>')
    # flames inside
    for (fx, fs) in ((-110, 0.8), (-30, 1.05), (60, 0.9)):
        parts.append(flame(cx + fx - 100 * fs * 0.5, int(h * 0.98) - 260 * fs, fs))
    # floor and anvil
    parts.append(f'<rect x="0" y="{int(h * 0.86)}" width="{w}" height="{h}" fill="{INK}"/>')
    parts.append(anvil(cx - 500, int(h * 0.62), 1.6, edge=GOLD))
    parts.append(hammer(cx - 380, int(h * 0.40), 1.1, -30))
    # sparks
    for i in range(34):
        x = cx - 520 + (i * 97) % 760
        y = int(h * 0.08) + (i * 53) % int(h * 0.5)
        parts.append(ember_dot(x, y, 2 + i % 4, GOLD if i % 2 else EMBER, 0.45 + (i % 5) * 0.1))
    for (x, y, r) in ((cx - 300, int(h * 0.30), 16), (cx + 300, int(h * 0.22), 12), (cx - 120, int(h * 0.16), 10)):
        parts.append(sparkle(x, y, r))
    # left fade so text stays readable
    parts.append(f'<rect x="0" y="0" width="{int(w * 0.42)}" height="{h}" fill="{BG0}" opacity="0.35"/>')
    return "".join(parts)


# ── jobs: what to render where ────────────────────────────────────────────
WEB = "server/prompt_factory/web/static/img/"
DESK = "desktop/art/"
AND = "android/app/src/main/res/"

ART: dict[str, tuple[int, int, str]] = {}
JOBS: list[dict] = []


def add(name, w, h, body, outs):
    ART[name] = (w, h, body)
    for (path, ow, oh, fmt) in outs:
        JOBS.append({"svg": f"svg/{name}.svg", "out": path, "w": ow, "h": oh, "fmt": fmt})


def build():
    logo_tile = tile(logo_mark())
    add("logo", 512, 512, logo_tile, [
        (WEB + "favicon.png", 128, 128, "png"),
        (WEB + "pwa/icon-180.png", 180, 180, "png"),
        (WEB + "pwa/icon-192.png", 192, 192, "png"),
        (WEB + "pwa/icon-512.png", 512, 512, "png"),
        (DESK + "favicon.png", 128, 128, "png"),
        (AND + "drawable/forge_mark.png", 180, 180, "png"),
        (AND + "drawable/login_mark.webp", 512, 512, "webp"),
    ] + [(AND + f"mipmap-{d}/ic_launcher.png", s, s, "png") for d, s in
         (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192))])
    round_logo = (f'<circle cx="256" cy="256" r="248" fill="url(#bgv)"/>'
                  f'<circle cx="256" cy="256" r="244" fill="none" stroke="{VIOLET_D}" stroke-width="8"/>'
                  + g(logo_mark(), 40, 40, 0.84))
    add("logo_round", 512, 512, round_logo,
        [(AND + f"mipmap-{d}/ic_launcher_round.png", s, s, "png") for d, s in
         (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192))])
    # adaptive icon foreground: art inside the 66% safe zone of a 432 canvas
    add("launcher_fg", 512, 512, g(logo_mark(), 256 - 256 * 0.6, 256 - 256 * 0.6, 0.6),
        [(AND + "drawable/ic_launcher_foreground.png", 432, 432, "png")])
    add("hero", 1216, 832, hero_art(), [(WEB + "hero.webp", 1216, 832, "webp"), (DESK + "hero.webp", 1216, 832, "webp")])
    add("backdrop", 1152, 768, hero_art(1152, 768), [(AND + "drawable/login_backdrop.webp", 1152, 768, "webp")])
    for mood, name in (("idle", "mascot_idle"), ("working", "mascot_working"), ("laugh", "mascot_laugh"), ("empty", "mascot_empty")):
        outs = [(WEB + f"{name}.webp", 768, 768, "webp")]
        if mood == "idle":
            outs.append((DESK + "mascot_idle.webp", 768, 768, "webp"))
        add(name, 512, 512, mascot(mood), outs)
    add("loading", 512, 512, mascot_loading(), [(WEB + "loading.webp", 512, 512, "webp")])
    add("fail", 512, 512, mascot("fail"), [(WEB + "fail.webp", 512, 512, "webp")])
    add("banish", 512, 512, banish_art(), [(WEB + "banish.webp", 512, 512, "webp")])
    add("llm_offline", 512, 512, mascot_offline(), [(WEB + "llm_offline.webp", 512, 512, "webp")])
    add("evolve_sigil", 512, 512, sigil_icon(), [(WEB + "evolve_sigil.webp", 512, 512, "webp"), (DESK + "evolve_sigil.webp", 512, 512, "webp")])
    add("eye_open", 512, 512, eye_icon(False), [(WEB + "eye_open.webp", 256, 256, "webp")])
    add("eye_closed", 512, 512, eye_icon(True), [(WEB + "eye_closed.webp", 256, 256, "webp")])
    add("lock_open", 512, 512, lock_icon(True), [(WEB + "lock_open.webp", 256, 256, "webp")])
    add("lock_closed", 512, 512, lock_icon(False), [(WEB + "lock_closed.webp", 256, 256, "webp")])
    add("gear", 512, 512, glow(256, 256, 240, "glowViolet") + gear_icon(), [(WEB + "gear.webp", 512, 512, "webp"), (DESK + "gear.webp", 512, 512, "webp")])
    add("monster_grow", 1832, 804, grow_art(), [(WEB + "monster_grow.webp", 1832, 804, "webp"), (DESK + "monster_grow.webp", 1832, 804, "webp")])
    vault = {"keys": key_icon(), "outposts": network_icon(), "grimoire": book_icon(), "scrying": orb_icon(),
             "spawning": wand_icon(), "users": people_icon(), "storage": chest_icon(), "decrees": scroll_icon()}
    for k, body in vault.items():
        add(f"vault_{k}", 512, 512, body, [(WEB + f"vault/{k}.webp", 256, 256, "webp")])
    tabs = {"tab_mountain": mountain_icon(), "tab_conjure": tile(wand_icon()), "tab_queue": list_icon(),
            "tab_gallery": frame_icon(), "tab_lab": flask_icon(), "tab_anim": film_icon(),
            "tab_t2v": t2v_icon(), "tab_vault": vault_icon(), "ic_transmute": transmute_icon()}
    for k, body in tabs.items():
        add(k, 512, 512, body, [(AND + f"drawable/{k}.webp", 256, 256, "webp")])


def main():
    build()
    SVG_DIR.mkdir(exist_ok=True)
    for name, (w, h, body) in ART.items():
        (SVG_DIR / f"{name}.svg").write_text(svg(w, h, body), encoding="utf-8")
    (HERE / "jobs.json").write_text(json.dumps(JOBS, indent=1), encoding="utf-8")
    print(f"{len(ART)} svg, {len(JOBS)} outputs")


if __name__ == "__main__":
    main()
