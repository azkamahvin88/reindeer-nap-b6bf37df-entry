#!/usr/bin/env python3
"""One wordless picture: Santa's reindeer caught napping on the job.

Draws a flat picture-book scene with nothing but the standard library:
shapes are rasterised into an RGB buffer at twice the final size, box
downscaled for clean edges, and written as a PNG to /output/entry.png
(or $MAKEFUN_OUTPUT_DIR/entry.png, falling back to ./entry.png locally).
Fully deterministic: every star and snowflake comes from a seeded RNG.
"""

import math
import os
import random
import struct
import zlib

W = H = 1024          # final image size (the gate allows at most 1024x1024)
SS = 2                # supersampling factor while drawing
DW, DH = W * SS, H * SS

# Palette: warm Christmas night, big flat shapes, dark ink outlines.
INK = (38, 30, 52)
SKY_TOP = (16, 24, 64)
SKY_LOW = (44, 78, 128)
MOON = (250, 238, 196)
SNOW = (240, 246, 255)
SNOW_SHADE = (196, 216, 242)
PINE = (18, 66, 62)
PINE_DARK = (12, 46, 48)
BROWN = (166, 106, 62)
BROWN_DARK = (128, 76, 42)
CREAM = (246, 222, 184)
ANTLER = (222, 184, 128)
RED = (205, 42, 48)
RED_DARK = (158, 28, 38)
GOLD = (246, 184, 64)
GREEN = (42, 140, 84)
PINK = (244, 138, 158)
SKIN = (248, 196, 156)
WHITE = (255, 252, 246)
ZZZ = (186, 220, 255)


class Canvas:
    """A tiny RGB rasteriser: polygons, ellipses and thick strokes."""

    def __init__(self, width, height):
        self.w = width
        self.h = height
        self.px = bytearray(width * height * 3)

    def _span(self, y, x0, x1, color, alpha):
        if y < 0 or y >= self.h:
            return
        x0 = max(0, int(math.ceil(x0)))
        x1 = min(self.w - 1, int(math.floor(x1)))
        if x1 < x0:
            return
        base = (y * self.w + x0) * 3
        n = x1 - x0 + 1
        if alpha >= 1.0:
            self.px[base:base + n * 3] = bytes(color) * n
        else:
            r, g, b = color
            keep = 1.0 - alpha
            for i in range(base, base + n * 3, 3):
                self.px[i] = int(self.px[i] * keep + r * alpha)
                self.px[i + 1] = int(self.px[i + 1] * keep + g * alpha)
                self.px[i + 2] = int(self.px[i + 2] * keep + b * alpha)

    def poly(self, pts, color, alpha=1.0):
        """Scanline even-odd polygon fill; points are in final-image units."""
        pts = [(x * SS, y * SS) for x, y in pts]
        ys = [p[1] for p in pts]
        y_lo = max(0, int(math.floor(min(ys))))
        y_hi = min(self.h - 1, int(math.ceil(max(ys))))
        edges = list(zip(pts, pts[1:] + pts[:1]))
        for y in range(y_lo, y_hi + 1):
            yc = y + 0.5
            hits = []
            for (ax, ay), (bx, by) in edges:
                if (ay <= yc < by) or (by <= yc < ay):
                    hits.append(ax + (yc - ay) * (bx - ax) / (by - ay))
            hits.sort()
            for i in range(0, len(hits) - 1, 2):
                self._span(y, hits[i], hits[i + 1], color, alpha)

    def ellipse(self, cx, cy, rx, ry, color, rot=0.0, alpha=1.0):
        pts = []
        cr, sr = math.cos(rot), math.sin(rot)
        for i in range(72):
            t = 2 * math.pi * i / 72
            ex, ey = rx * math.cos(t), ry * math.sin(t)
            pts.append((cx + ex * cr - ey * sr, cy + ex * sr + ey * cr))
        self.poly(pts, color, alpha)

    def circle(self, cx, cy, r, color, alpha=1.0):
        self.ellipse(cx, cy, r, r, color, alpha=alpha)

    def stroke(self, pts, width, color, alpha=1.0):
        """Thick polyline with round joints, stamped along each segment."""
        r = width * SS / 2.0
        scaled = [(x * SS, y * SS) for x, y in pts]
        for (ax, ay), (bx, by) in zip(scaled, scaled[1:]):
            dist = math.hypot(bx - ax, by - ay)
            steps = max(1, int(dist / max(2.0, r * 0.45)))
            for i in range(steps + 1):
                x = ax + (bx - ax) * i / steps
                y = ay + (by - ay) * i / steps
                for yy in range(int(y - r), int(y + r) + 1):
                    dy = yy + 0.5 - y
                    if abs(dy) < r:
                        dx = math.sqrt(r * r - dy * dy)
                        self._span(yy, x - dx, x + dx, color, alpha)

    def outline_poly(self, pts, width, color=INK):
        self.stroke(list(pts) + [pts[0]], width, color)

    def shape(self, pts, fill, width=7, alpha=1.0):
        """Filled polygon with an ink outline."""
        self.poly(pts, fill, alpha)
        if width:
            self.outline_poly(pts, width)

    def blob(self, cx, cy, rx, ry, fill, rot=0.0, width=7, alpha=1.0):
        """Filled ellipse with an ink outline."""
        if width:
            self.ellipse(cx, cy, rx + width / 2, ry + width / 2, INK, rot)
        self.ellipse(cx, cy, rx, ry, fill, rot, alpha)


def bez(p0, p1, p2, p3, n=28):
    """Sample a cubic Bezier curve."""
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((
            u ** 3 * p0[0] + 3 * u * u * t * p1[0]
            + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
            u ** 3 * p0[1] + 3 * u * u * t * p1[1]
            + 3 * u * t * t * p2[1] + t ** 3 * p3[1],
        ))
    return out


def arc(cx, cy, rx, ry, a0, a1, n=28):
    return [(cx + rx * math.cos(a0 + (a1 - a0) * i / n),
             cy + ry * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


def rrect(x, y, w, h, r):
    """Rounded-rectangle polygon."""
    pts = []
    for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0),
                       (x + r, y + h - r, 90), (x + r, y + r, 180)):
        pts += arc(cx, cy, r, r, math.radians(a0), math.radians(a0 + 90), 8)
    return pts


def gift(c, x, y, w, h, box, ribbon, tilt=0.0):
    """A wrapped present, optionally tilted around its centre."""
    cx, cy = x + w / 2, y + h / 2
    cr, sr = math.cos(tilt), math.sin(tilt)

    def rot(pts):
        return [(cx + (px - cx) * cr - (py - cy) * sr,
                 cy + (px - cx) * sr + (py - cy) * cr) for px, py in pts]

    c.shape(rot(rrect(x, y, w, h, 8)), box, 6)
    c.shape(rot([(cx - 9, y), (cx + 9, y), (cx + 9, y + h), (cx - 9, y + h)]),
            ribbon, 0)
    c.shape(rot([(x, cy - 8), (x + w, cy - 8), (x + w, cy + 8), (x, cy + 8)]),
            ribbon, 0)
    c.blob(cx - 16, y - 8, 17, 10, ribbon, rot=-0.5, width=5)
    c.blob(cx + 16, y - 8, 17, 10, ribbon, rot=0.5, width=5)


def pine(c, x, base, height, color):
    """A snowy pine silhouette."""
    w = height * 0.34
    c.shape([(x - 9, base), (x + 9, base), (x + 7, base - height * 0.16),
             (x - 7, base - height * 0.16)], BROWN_DARK, 0)
    for i, frac in enumerate((1.0, 0.78, 0.54)):
        tier_base = base - height * (0.10 + 0.24 * i)
        tier_top = tier_base - height * 0.42
        half = w * frac
        c.shape([(x - half, tier_base), (x + half, tier_base), (x, tier_top)],
                color, 0)
        c.stroke([(x - half * 0.55, tier_base - height * 0.13),
                  (x, tier_top + height * 0.10),
                  (x + half * 0.55, tier_base - height * 0.13)],
                 7, SNOW, alpha=0.85)


def draw_sky(c, rng):
    for row in range(DH):
        t = row / DH
        col = tuple(int(SKY_TOP[i] + (SKY_LOW[i] - SKY_TOP[i]) * t)
                    for i in range(3))
        c._span(row, 0, DW - 1, col, 1.0)
    for _ in range(150):
        x, y = rng.uniform(8, W - 8), rng.uniform(8, 560)
        r = rng.choice((2.2, 2.2, 3.2, 4.2))
        c.circle(x, y, r, WHITE, alpha=rng.uniform(0.45, 0.95))
    # Moon, top left, with a soft halo.
    c.circle(138, 128, 92, MOON, alpha=0.16)
    c.circle(138, 128, 72, MOON, alpha=0.20)
    c.blob(138, 128, 58, 58, MOON, width=6)
    for x, y, r in ((116, 108, 11), (158, 146, 8), (132, 158, 6)):
        c.circle(x, y, r, (232, 214, 164), alpha=0.8)


def draw_ground(c):
    hill = bez((-40, 700), (260, 628), (620, 668), (1064, 612), 36)
    c.poly(hill + [(1064, 1064), (-40, 1064)], SNOW)
    c.stroke(hill, 6, SNOW_SHADE)
    # Gentle drifts.
    c.ellipse(180, 972, 300, 62, SNOW_SHADE, alpha=0.45)
    c.ellipse(850, 1006, 320, 66, SNOW_SHADE, alpha=0.40)
    c.ellipse(560, 884, 430, 54, SNOW_SHADE, alpha=0.30)


def draw_sleigh_and_santa(c):
    # Waiting sleigh, right side, loaded with gifts.
    c.ellipse(812, 806, 215, 30, SNOW_SHADE, alpha=0.75)      # shadow
    gift(c, 664, 492, 88, 80, (146, 84, 180), GOLD, tilt=-0.10)
    gift(c, 690, 408, 84, 76, GREEN, GOLD, tilt=0.08)
    gift(c, 884, 452, 88, 80, (64, 110, 190), WHITE, tilt=-0.06)
    # Gift sack bulging behind the seat.
    sack = (bez((688, 612), (664, 512), (724, 452), (798, 470), 20)
            + bez((798, 470), (884, 492), (918, 556), (902, 630), 20)
            + [(688, 612)])
    c.shape(sack, GREEN, 7)
    c.stroke(bez((706, 560), (780, 524), (848, 540), (896, 588)), 8,
             (30, 104, 62))
    # Sleigh body: a red boat curve with a gold rim.
    body = (bez((640, 596), (676, 716), (760, 764), (856, 748), 24)
            + bez((856, 748), (946, 732), (992, 660), (986, 576), 24)
            + bez((986, 576), (900, 624), (724, 640), (640, 596), 24))
    c.shape(body, RED, 8)
    rim = bez((640, 596), (724, 640), (900, 624), (986, 576), 30)
    c.stroke(rim, 17, GOLD)
    # Festive bulbs strung along the rim.
    bulb_colors = (RED, GOLD, GREEN, (96, 180, 255), PINK)
    for i, (bx, by) in enumerate(rim[::3]):
        c.circle(bx, by + 16, 13, bulb_colors[i % len(bulb_colors)],
                 alpha=0.35)
        c.blob(bx, by + 16, 8, 8, bulb_colors[i % len(bulb_colors)], width=3)
    curl = arc(958, 556, 34, 34, math.radians(-40), math.radians(300), 30)
    c.stroke(curl, 15, GOLD)
    c.stroke([(700, 742), (694, 792)], 13, GOLD)
    c.stroke([(918, 730), (926, 792)], 13, GOLD)
    runner = (bez((618, 806), (760, 828), (930, 822), (1006, 772), 26)
              + arc(1006, 742, 30, 30, math.radians(90), math.radians(-90), 16))
    c.stroke(runner, 15, INK)
    c.stroke(runner, 9, GOLD)

    # Santa seated in the sleigh, waiting: coat down to the sleigh rim,
    # one boot up on the rim tapping, arms crossed over his belly.
    sx = 812
    coat = [(sx - 78, 620), (sx - 62, 402), (sx + 62, 402), (sx + 78, 620),
            (sx + 36, 638), (sx - 36, 638)]
    c.shape(coat, RED, 8)
    c.shape([(sx - 74, 566), (sx + 74, 566), (sx + 77, 604), (sx - 77, 604)],
            INK, 0)                                            # belt
    c.shape(rrect(sx - 21, 566, 42, 38, 6), GOLD, 5)           # buckle
    c.shape([(sx - 78, 606), (sx + 78, 606), (sx + 78, 638), (sx - 78, 638)],
            WHITE, 0)                                          # coat trim
    # Tapping boot propped on the sleigh's front curl, with motion arcs.
    c.stroke([(sx + 58, 600), (sx + 108, 566)], 32, INK)
    c.stroke([(sx + 58, 600), (sx + 108, 566)], 23, RED_DARK)
    c.blob(sx + 128, 556, 34, 16, INK, rot=-0.4, width=0)
    for r in (24, 42):
        c.stroke(arc(sx + 158, 600, r, r * 0.62,
                     math.radians(-75), math.radians(30), 18), 6, WHITE)
    # Beard, face, hat.
    beard = (bez((sx - 56, 338), (sx - 66, 430), (sx - 30, 486), (sx, 492), 18)
             + bez((sx, 492), (sx + 30, 486), (sx + 66, 430), (sx + 56, 338), 18)
             + [(sx - 56, 338)])
    c.shape(beard, WHITE, 7)
    c.blob(sx, 330, 47, 44, SKIN, width=7)
    c.blob(sx - 20, 352, 13, 9, PINK, width=0, alpha=0.75)     # cheeks
    c.blob(sx + 20, 352, 13, 9, PINK, width=0, alpha=0.75)
    c.circle(sx - 23, 330, 5.5, INK)                           # eyes, sideways
    c.circle(sx + 9, 330, 5.5, INK)                            # glare at sleeper
    c.stroke([(sx - 30, 314), (sx - 6, 322)], 7, WHITE)        # stern brows
    c.stroke([(sx + 28, 314), (sx + 4, 322)], 7, WHITE)
    c.blob(sx, 346, 10, 8, (240, 150, 130), width=4)           # nose
    c.stroke(arc(sx, 366, 30, 14, math.radians(15), math.radians(165), 16),
             9, WHITE)                                         # moustache
    hat = (bez((sx - 52, 306), (sx - 30, 238), (sx + 42, 222), (sx + 74, 268), 20)
           + bez((sx + 74, 268), (sx + 92, 296), (sx + 84, 322), (sx + 62, 330), 14)
           + [(sx - 52, 306)])
    c.shape(hat, RED, 7)
    c.shape(rrect(sx - 58, 292, 118, 30, 14), WHITE, 6)
    c.blob(sx + 78, 338, 20, 20, WHITE, width=6)
    # Crossed arms over the belly, drawn last so they read clearly:
    # two fat diagonal strokes, white cuffs, mittens tucked at the elbows.
    c.stroke([(sx - 76, 486), (sx + 58, 556)], 46, INK)
    c.stroke([(sx - 76, 486), (sx + 58, 556)], 35, RED)
    c.stroke([(sx + 76, 486), (sx - 58, 556)], 46, INK)
    c.stroke([(sx + 76, 486), (sx - 58, 556)], 35, RED_DARK)
    c.blob(sx + 66, 560, 20, 20, WHITE, width=5)
    c.blob(sx - 66, 560, 20, 20, WHITE, width=5)


def draw_reindeer(c):
    # Sprawled asleep in the foreground, head on the gift sack.
    c.ellipse(408, 896, 350, 42, SNOW_SHADE, alpha=0.8)        # shadow
    # Far legs, kicked out behind.
    c.stroke([(560, 800), (672, 856)], 52, INK)
    c.stroke([(560, 800), (672, 856)], 40, BROWN_DARK)
    c.blob(692, 864, 30, 21, INK, rot=0.4, width=0)
    c.stroke([(520, 742), (624, 700)], 52, INK)                # leg in the air
    c.stroke([(520, 742), (624, 700)], 40, BROWN_DARK)
    c.blob(646, 694, 30, 21, INK, rot=-0.35, width=0)
    # Body: one big horizontal oval, cream belly showing.
    c.blob(412, 772, 252, 128, BROWN, rot=-0.06, width=9)
    c.blob(430, 816, 196, 84, CREAM, rot=-0.05, width=0, alpha=0.95)
    c.blob(632, 688, 36, 30, WHITE, rot=0.5, width=6)         # fluffy tail
    # Gift sack pillow under the head.
    sack = (bez((88, 872), (70, 764), (150, 700), (238, 716), 20)
            + bez((238, 716), (318, 730), (344, 806), (322, 884), 20)
            + [(88, 872)])
    c.shape(sack, (64, 110, 190), 8)
    c.stroke(bez((104, 812), (190, 776), (272, 788), (320, 830)), 9,
             (44, 80, 146))
    # Tied knot and a stitched patch, so the pillow reads as a gift sack.
    c.blob(322, 742, 30, 20, (64, 110, 190), rot=0.6, width=6)
    c.stroke([(300, 726), (336, 756)], 10, GOLD)
    gift(c, 66, 884, 84, 70, RED, GOLD, tilt=0.08)
    gift(c, 300, 902, 76, 64, GREEN, WHITE, tilt=-0.07)
    # Near front leg draped over the sack, hoof dangling.
    c.stroke([(292, 786), (214, 852)], 56, INK)
    c.stroke([(292, 786), (214, 852)], 43, BROWN)
    c.blob(198, 866, 32, 22, INK, rot=0.25, width=0)
    # Neck and head, resting sideways on the sack.
    c.stroke([(300, 724), (238, 664)], 104, INK)
    c.stroke([(300, 724), (238, 664)], 90, BROWN)
    # Antlers first so the head overlaps their roots.
    for base, lean in (((196, 560), -1), ((262, 548), 1)):
        bx, by = base
        main = [(bx, by), (bx + 26 * lean, by - 74), (bx + 58 * lean, by - 138)]
        c.stroke(main, 21, INK)
        c.stroke(main, 13, ANTLER)
        for t, bl in ((0.38, 62), (0.68, 54)):
            px = bx + 58 * lean * t
            py = by - 138 * t
            branch = [(px, py), (px + bl * lean, py - 44)]
            c.stroke(branch, 17, INK)
            c.stroke(branch, 10, ANTLER)
    c.blob(150, 618, 34, 18, BROWN_DARK, rot=0.7, width=6)     # ear
    c.blob(150, 618, 20, 10, PINK, rot=0.7, width=0)
    c.blob(228, 632, 104, 88, BROWN, rot=0.16, width=9)        # head
    c.blob(158, 676, 62, 48, CREAM, rot=0.18, width=6)         # muzzle
    c.blob(104, 654, 27, 24, RED, width=6)                     # glowing nose
    c.circle(96, 645, 8, WHITE, alpha=0.9)
    c.circle(104, 654, 44, RED, alpha=0.14)
    # Closed, contented eye and a sleepy smile; tongue lolling out.
    c.stroke(arc(226, 618, 30, 20, math.radians(8), math.radians(172), 20),
             9, INK)
    c.stroke([(196, 640), (186, 654)], 6, INK)                 # lashes
    c.stroke([(224, 646), (220, 660)], 6, INK)
    c.stroke(arc(168, 692, 34, 20, math.radians(10), math.radians(150), 18),
             8, INK)
    tongue = (bez((150, 706), (138, 748), (156, 776), (180, 770), 14)
              + bez((180, 770), (202, 762), (198, 726), (186, 704), 14)
              + [(150, 706)])
    c.shape(tongue, PINK, 6)
    c.blob(268, 678, 24, 16, PINK, width=0, alpha=0.65)        # cheek


def draw_harness(c):
    """Half on: collar and one strap buckled, the rest loose in the snow."""
    # Slack reins from the collar curving away to the sleigh.
    for lift in (0, 34):
        rein = bez((322, 668 + lift), (486, 742 + lift),
                   (586, 700 + lift), (664, 622 + lift), 30)
        c.stroke(rein, 11, INK)
        c.stroke(rein, 6, RED_DARK)
    # One strap buckled across the body.
    strap = bez((372, 660), (404, 752), (420, 836), (446, 892), 24)
    c.stroke(strap, 34, INK)
    c.stroke(strap, 24, RED)
    c.shape(rrect(384, 742, 46, 40, 7), GOLD, 6)
    c.shape(rrect(396, 752, 22, 20, 4), RED_DARK, 0)
    for x, y in ((392, 700), (404, 812), (430, 862)):
        c.blob(x, y, 14, 14, GOLD, width=5)
        c.circle(x - 4, y - 4, 4, WHITE, alpha=0.9)
    # The other strap: undone, snaking loose across the snow in an S,
    # ending well short of the sleigh with its buckle open.
    loose = (bez((330, 724), (400, 856), (486, 872), (540, 922), 22)
             + bez((540, 922), (584, 962), (660, 958), (706, 922), 20))
    c.stroke(loose, 30, INK)
    c.stroke(loose, 20, RED)
    for x, y in ((452, 866), (566, 940)):
        c.blob(x, y, 13, 13, GOLD, width=5)
    c.shape(rrect(700, 898, 52, 44, 8), GOLD, 6)               # open buckle
    c.shape(rrect(714, 910, 24, 20, 4), SNOW, 0)
    # Bell collar around the neck, on but crooked.
    collar = arc(282, 678, 74, 88, math.radians(-118), math.radians(96), 34)
    c.stroke(collar, 38, INK)
    c.stroke(collar, 27, RED)
    for ang in (-70, -28, 14, 56):
        a = math.radians(ang)
        x, y = 282 + 74 * math.cos(a), 678 + 88 * math.sin(a)
        c.blob(x, y + 16, 16, 16, GOLD, width=5)
        c.circle(x - 5, y + 11, 4.5, WHITE, alpha=0.95)


def draw_zzz(c):
    """Three rising Z letters: a sleep symbol, not a word."""
    for x, y, size, width in ((330, 470, 44, 13), (392, 392, 62, 17),
                              (472, 292, 88, 23)):
        zed = [(x, y), (x + size, y), (x, y + size * 0.92),
               (x + size, y + size * 0.92)]
        c.stroke(zed, width + 9, INK)
        c.stroke(zed, width, ZZZ)


def draw_snowfall(c, rng):
    for _ in range(90):
        x, y = rng.uniform(6, W - 6), rng.uniform(6, H - 30)
        c.circle(x, y, rng.choice((3.0, 4.0, 5.2)), WHITE,
                 alpha=rng.uniform(0.35, 0.8))


def render():
    rng = random.Random(20261220)
    c = Canvas(DW, DH)
    draw_sky(c, rng)
    pine(c, 52, 726, 330, PINE_DARK)
    pine(c, 972, 706, 300, PINE_DARK)
    pine(c, 902, 690, 210, PINE)
    pine(c, 116, 700, 220, PINE)
    draw_ground(c)
    draw_sleigh_and_santa(c)
    draw_reindeer(c)
    draw_harness(c)
    draw_zzz(c)
    draw_snowfall(c, rng)
    # Box downscale SSxSS -> one pixel, for smooth edges.
    out = bytearray(W * H * 3)
    for y in range(H):
        for x in range(W):
            r = g = b = 0
            for dy in range(SS):
                base = ((y * SS + dy) * DW + x * SS) * 3
                for dx in range(SS):
                    i = base + dx * 3
                    r += c.px[i]
                    g += c.px[i + 1]
                    b += c.px[i + 2]
            o = (y * W + x) * 3
            n = SS * SS
            out[o], out[o + 1], out[o + 2] = r // n, g // n, b // n
    return bytes(out)


def write_png(path, rgb):
    """Write an 8-bit RGB PNG with zlib from the standard library."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)
    return len(png)


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    try:
        os.makedirs(out_dir, exist_ok=True)
        probe = os.path.join(out_dir, ".probe")
        with open(probe, "wb"):
            pass
        os.remove(probe)
    except OSError:
        out_dir = "."
    path = os.path.join(out_dir, "entry.png")
    size = write_png(path, render())
    print(f"wrote {path} {W}x{H} {size} bytes")


if __name__ == "__main__":
    main()
