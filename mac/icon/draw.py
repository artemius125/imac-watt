"""Примитивы рисования в духе значков Snow Leopard: градиенты, блик, мягкая тень, алюминий.

Только PIL, без numpy. Рисуем в увеличенном масштабе (S раз), потом уменьшаем LANCZOS —
так получаются гладкие края. Все координаты функций — в единицах итогового изображения.
"""
from PIL import Image, ImageDraw, ImageFilter, ImageChops


def gradient(w, h, stops, vertical=True):
    """Линейный градиент RGBA. stops: [(pos 0..1, (r,g,b[,a])), ...]."""
    w, h = max(1, int(w)), max(1, int(h))
    n = h if vertical else w
    strip = Image.new('RGBA', (1, n) if vertical else (n, 1))
    d = ImageDraw.Draw(strip)
    stops = [(p, tuple(c) + ((255,) if len(c) == 3 else ())) for p, c in stops]
    for i in range(n):
        t = i / max(1, n - 1)
        for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
            if p0 <= t <= p1:
                k = 0 if p1 == p0 else (t - p0) / (p1 - p0)
                c = tuple(int(round(a + (b - a) * k)) for a, b in zip(c0, c1))
                break
        else:
            c = stops[-1][1] if t > stops[-1][0] else stops[0][1]
        d.point((0, i) if vertical else (i, 0), c)
    return strip.resize((w, h), Image.NEAREST)


def rounded_mask(size, box, radius):
    m = Image.new('L', size, 0)
    ImageDraw.Draw(m).rounded_rectangle(box, radius=radius, fill=255)
    return m


def ellipse_mask(size, box):
    m = Image.new('L', size, 0)
    ImageDraw.Draw(m).ellipse(box, fill=255)
    return m


def polygon_mask(size, pts):
    m = Image.new('L', size, 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m


def paste_gradient(canvas, box, stops, mask, vertical=True):
    """Залить область box градиентом через маску (маска — размера canvas)."""
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    g = gradient(x1 - x0, y1 - y0, stops, vertical)
    layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    layer.paste(g, (x0, y0))
    canvas.alpha_composite(Image.composite(layer, Image.new('RGBA', canvas.size, (0, 0, 0, 0)), mask))


def fill_mask(canvas, color, mask):
    layer = Image.new('RGBA', canvas.size, tuple(color) + ((255,) if len(color) == 3 else ()))
    canvas.alpha_composite(Image.composite(layer, Image.new('RGBA', canvas.size, (0, 0, 0, 0)), mask))


def shadow(canvas, mask, blur, alpha, offset=(0, 0), color=(0, 0, 0)):
    """Мягкая тень по маске."""
    m = mask.filter(ImageFilter.GaussianBlur(blur)) if blur else mask
    m = m.point(lambda v: int(v * alpha))
    layer = Image.new('RGBA', canvas.size, tuple(color) + (0,))
    layer.putalpha(m)
    if offset != (0, 0):
        layer = ImageChops.offset(layer, int(offset[0]), int(offset[1]))
    canvas.alpha_composite(layer)


def gloss(canvas, mask, box, strength=0.28):
    """Диагональный блик Snow Leopard: белый, сильнее слева-сверху, к диагонали сходит в ноль."""
    x0, y0, x1, y1 = box
    w, h = int(x1 - x0), int(y1 - y0)
    # маска блика: верхняя часть над «дугой», с плавным спадом
    g = Image.new('L', (w, h), 0)
    d = ImageDraw.Draw(g)
    # дуга: эллипс, сдвинутый вверх — верхняя половина светлая
    d.ellipse((-w * 0.25, -h * 1.15, w * 1.35, h * 0.72), fill=255)
    grad = gradient(w, h, [(0, (255, 255, 255)), (1, (0, 0, 0))], vertical=True).convert('L')
    g = ImageChops.multiply(g, grad)
    g = g.point(lambda v: int(v * strength))
    full = Image.new('L', canvas.size, 0)
    full.paste(g, (int(x0), int(y0)))
    full = ImageChops.multiply(full, mask)
    fill_mask(canvas, (255, 255, 255), full)


def alu_stops(light=1.0):
    """Алюминий iMac: светлый верх, темнее низ, лёгкая холодность."""
    def c(v):
        return tuple(min(255, int(x * light)) for x in v)
    return [(0, c((236, 237, 239))), (0.5, c((208, 210, 214))), (1, c((178, 181, 187)))]


def finish(canvas, size):
    """Уменьшить с супер-сэмплингом до итогового размера."""
    if canvas.size[0] == size:
        return canvas
    return canvas.resize((size, size), Image.LANCZOS)
