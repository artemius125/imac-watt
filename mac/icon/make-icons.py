#!/usr/bin/env python3
"""Значки Watt.app: Watt.icns (16…512) и глиф молнии для строки меню (18x18, чёрный и белый).

Запуск на Linux: mac/icon/make-icons.py (нужен только Pillow). Результат — в Resources бандла.
Значок программы — в духе Snow Leopard: круглый прибор с алюминиевым ободом, тёмным стеклом и
бликом, цветная шкала от зелёного к красному, стрелка, жёлтая молния. Маленькие размеры
рисуются той же функцией с упрощениями (без молнии и делений там, где они не читаются).
"""
import math
import os
import sys

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from draw import alu_stops, ellipse_mask, fill_mask, finish, gloss, paste_gradient, polygon_mask, shadow   # noqa: E402
from icns import pack_icns   # noqa: E402

RES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'Watt.app', 'Contents', 'Resources')

BOLT = [(0.55, 0.0), (0.18, 0.56), (0.47, 0.56), (0.30, 1.0), (0.85, 0.40), (0.55, 0.40), (0.76, 0.0)]


def bolt_pts(cx, cy, w, h):
    return [(cx - w / 2 + x * w, cy - h / 2 + y * h) for x, y in BOLT]


def lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def scale_color(t):
    """0..1 вдоль шкалы: зелёный → жёлтый → оранжевый → красный."""
    stops = [(0.0, (92, 190, 70)), (0.5, (235, 205, 60)), (0.78, (240, 140, 40)), (1.0, (220, 50, 40))]
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        if p0 <= t <= p1:
            return lerp(c0, c1, (t - p0) / (p1 - p0))
    return stops[-1][1]


def draw_watt(size):
    S = 8 if size <= 48 else 4
    N = size * S
    u = N / 512.0
    tiny, small = size <= 16, size <= 32
    img = Image.new('RGBA', (N, N), (0, 0, 0, 0))
    cx = cy = 256
    R = 236 if not tiny else 244                  # внешний радиус обода
    ring = (26 if not small else 34) if not tiny else 40

    def circ(r):
        return (cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u

    # тень
    if not tiny:
        shadow(img, ellipse_mask(img.size, circ(R)), 12 * u, 0.4, offset=(0, 10 * u))
    # обод — алюминий, с тёмной кромкой
    ring_mask = ImageChops.subtract(ellipse_mask(img.size, circ(R)), ellipse_mask(img.size, circ(R - ring)))
    paste_gradient(img, circ(R), alu_stops(), ring_mask)
    fill_mask(img, (70, 72, 76, 210), ImageChops.subtract(ellipse_mask(img.size, circ(R)), ellipse_mask(img.size, circ(R - 2.5))))
    fill_mask(img, (40, 41, 44, 230), ImageChops.subtract(ellipse_mask(img.size, circ(R - ring + 2.5)), ellipse_mask(img.size, circ(R - ring))))
    # тёмное стекло
    Rf = R - ring
    face = ellipse_mask(img.size, circ(Rf))
    paste_gradient(img, circ(Rf), [(0, (52, 54, 58)), (0.6, (24, 25, 28)), (1, (10, 10, 12))], face)
    # шкала: дуга 270° от «7 часов» через верх до «5 часов»
    d = ImageDraw.Draw(img)
    r_out = Rf - (16 if not small else 10)
    width = (34 if not small else 44) * u
    a0, a1 = 135, 405
    step = 1 if not small else 3
    for a in range(a0, a1, step):
        t = (a - a0) / float(a1 - a0)
        d.arc(circ(r_out), a, a + step + 0.6, fill=scale_color(t) + (255,), width=int(width))
    # деления
    if not small:
        for i in range(10):
            a = math.radians(a0 + i * (a1 - a0) / 9.0)
            r1, r2 = r_out - width / u - 4, r_out - width / u - (26 if i % 3 == 0 else 16)
            d.line([((cx + r1 * math.cos(a)) * u, (cy + r1 * math.sin(a)) * u),
                    ((cx + r2 * math.cos(a)) * u, (cy + r2 * math.sin(a)) * u)],
                   fill=(230, 232, 236, 220), width=int((5 if i % 3 == 0 else 3) * u))
    # стрелка — на 40 % шкалы
    ang = math.radians(a0 + 0.42 * (a1 - a0))
    tip_r, tail_r = r_out - 6, 44
    hw = (11 if not small else 16) * u
    px, py = math.cos(ang), math.sin(ang)
    nx, ny = -py, px
    tip = ((cx + tip_r * px) * u, (cy + tip_r * py) * u)
    base1 = ((cx - tail_r * px) * u + nx * hw, (cy - tail_r * py) * u + ny * hw)
    base2 = ((cx - tail_r * px) * u - nx * hw, (cy - tail_r * py) * u - ny * hw)
    needle = polygon_mask(img.size, [tip, base1, base2])
    if not tiny:
        shadow(img, needle, 5 * u, 0.5, offset=(0, 4 * u))
    fill_mask(img, (245, 246, 248), needle)
    if not small:
        # красный кончик
        tip_mask = ImageChops.multiply(needle, ellipse_mask(img.size, circ(r_out + 4)))
        tip_mask = ImageChops.subtract(tip_mask, ellipse_mask(img.size, circ(r_out - 56)))
        fill_mask(img, (225, 60, 50), tip_mask)
    # ось
    hub = (28 if not small else 40)
    hub_mask = ellipse_mask(img.size, circ(hub))
    paste_gradient(img, circ(hub), [(0, (150, 152, 158)), (1, (60, 62, 66))], hub_mask)
    fill_mask(img, (20, 20, 22), ellipse_mask(img.size, circ(hub * 0.45)))
    # молния
    if not small:
        bw, bh = 74, 128
        bcx, bcy = cx, cy + 118
        bm = polygon_mask(img.size, [(x * u, y * u) for x, y in bolt_pts(bcx, bcy, bw, bh)])
        shadow(img, bm, 6 * u, 0.6, offset=(0, 4 * u))
        paste_gradient(img, ((bcx - bw / 2) * u, (bcy - bh / 2) * u, (bcx + bw / 2) * u, (bcy + bh / 2) * u),
                       [(0, (255, 232, 110)), (1, (245, 170, 30))], bm)
    # блик на стекле
    if not tiny:
        gloss(img, face, circ(Rf), strength=0.20 if not small else 0.28)
    return finish(img, size)


def draw_menubar(kind):
    """Молния для строки меню: холст 11x18 (узкий, чтобы цифры стояли вплотную), 'on' чёрная,
    'alt' белая (на синей подсветке)."""
    S = 8
    W, H = 11, 18
    img = Image.new('RGBA', (W * S, H * S), (0, 0, 0, 0))
    col = (0, 0, 0, 255) if kind == 'on' else (255, 255, 255, 255)
    ImageDraw.Draw(img).polygon([(x * S, y * S) for x, y in bolt_pts(5.5, 9, 9.5, 15)], fill=col)
    return img.resize((W, H), Image.LANCZOS)


def main():
    out = os.path.abspath(RES)
    sizes = {s: draw_watt(s) for s in (16, 32, 48, 128, 256, 512)}
    with open(os.path.join(out, 'Watt.icns'), 'wb') as f:
        f.write(pack_icns(sizes))
    sizes[512].save(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'preview-512.png'))
    draw_menubar('on').save(os.path.join(out, 'menubar.png'))
    draw_menubar('alt').save(os.path.join(out, 'menubar-alt.png'))
    print('готово:', out)


if __name__ == '__main__':
    main()
