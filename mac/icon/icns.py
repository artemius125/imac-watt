"""Упаковка .icns для Mac OS X 10.6 без iconutil (его нет до 10.7).

Snow Leopard читает PNG-типы ic08 (256) и ic09 (512), но 16/32/48/128 у него — старые
типы is32/il32/ih32/it32 (RGB, RLE-упаковка по каналам) с масками s8mk/l8mk/h8mk/t8mk.
Если положить только PNG, Finder будет уменьшать 256 до 16 — мыло в списках и в Dock.
Поэтому кладём всё: маленькие размеры рисуются отдельно, под пиксельную сетку.

    pack_icns({16: img16, 32: img32, 48: img48, 128: img128, 256: img256, 512: img512}) -> bytes
"""
import io
import struct

LEGACY = {16: (b'is32', b's8mk'), 32: (b'il32', b'l8mk'), 48: (b'ih32', b'h8mk'), 128: (b'it32', b't8mk')}
PNG = {256: b'ic08', 512: b'ic09', 1024: b'ic10'}


def _rle_channel(data):
    """RLE в стиле PackBits, как в icns: 0x00..0x7F = n+1 литералов, 0x80..0xFF = повтор (n-125) раз."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        # повтор?
        run = 1
        while i + run < n and data[i + run] == data[i] and run < 130:
            run += 1
        if run >= 3:
            out.append(125 + run)
            out.append(data[i])
            i += run
            continue
        # литералы до следующего повтора (>=3) или до 128 байт
        j = i
        while j < n and j - i < 128:
            r = 1
            while j + r < n and data[j + r] == data[j] and r < 3:
                r += 1
            if r >= 3:
                break
            j += 1
        if j == i:
            j = i + 1
        out.append(j - i - 1)
        out += data[i:j]
        i = j
    return bytes(out)


def _legacy(img):
    rgba = img.convert('RGBA')
    px = rgba.tobytes()
    r, g, b, a = px[0::4], px[1::4], px[2::4], px[3::4]
    body = _rle_channel(r) + _rle_channel(g) + _rle_channel(b)
    return body, a


def _element(typ, data):
    return typ + struct.pack('>I', len(data) + 8) + data


def pack_icns(images):
    """images: {размер: PIL.Image} -> bytes файла .icns."""
    parts = b''
    for size in sorted(images):
        img = images[size]
        assert img.size == (size, size), (img.size, size)
        if size in LEGACY:
            typ, mask = LEGACY[size]
            body, alpha = _legacy(img)
            if size == 128:
                body = b'\0\0\0\0' + body   # it32 начинается с четырёх нулевых байт
            parts += _element(typ, body) + _element(mask, alpha)
        elif size in PNG:
            buf = io.BytesIO()
            img.convert('RGBA').save(buf, 'PNG', optimize=True)
            parts += _element(PNG[size], buf.getvalue())
        else:
            raise ValueError(f'размер {size} не поддерживается')
    return b'icns' + struct.pack('>I', len(parts) + 8) + parts
