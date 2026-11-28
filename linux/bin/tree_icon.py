"""tree_icon.py: the tree app's home-screen icon, drawn with the standard library (a soft green tree with a warm star on a dark rounded square).

    png(size) -> PNG bytes (supersampled)       SVG -> the same picture as vector

iOS wants a PNG for the Home Screen (apple-touch-icon 180 x 180); the manifest also lists 192 and 512. Python 3.9, standard library only.
"""
import struct
import zlib

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" gradientTransform="rotate(90)">'
       '<stop offset="0" stop-color="#16231d"/><stop offset="1" stop-color="#0b120f"/></linearGradient></defs>'
       '<rect width="64" height="64" rx="14" fill="url(#g)"/>'
       '<path d="M32 14 L44 31 H38 L47 43 H17 L26 31 H20 Z" fill="#3f9b6a"/><rect x="29" y="43" width="6" height="7" fill="#7a5a3a"/>'
       '<circle cx="32" cy="12" r="3.4" fill="#f2c96b"/></svg>')

BG_TOP, BG_BOTTOM = (22, 35, 29), (11, 18, 15)
# triangles in unit coordinates: two tiers of the tree
TIERS = [((0.5, 0.22), (0.69, 0.48), (0.31, 0.48)), ((0.5, 0.36), (0.74, 0.69), (0.26, 0.69))]
TRUNK = (0.455, 0.69, 0.545, 0.79)
STAR = (0.5, 0.185, 0.055)


def _in_round_square(x, y, r=0.22):
    dx, dy = max(abs(x - 0.5) - (0.5 - r), 0.0), max(abs(y - 0.5) - (0.5 - r), 0.0)
    return dx * dx + dy * dy <= r * r


def _in_tri(x, y, tri):
    (xa, ya), (xb, yb), (xc, yc) = tri
    det = (yb - yc) * (xa - xc) + (xc - xb) * (ya - yc)
    a = ((yb - yc) * (x - xc) + (xc - xb) * (y - yc)) / det
    b = ((yc - ya) * (x - xc) + (xa - xc) * (y - yc)) / det
    return a >= 0 and b >= 0 and a + b <= 1


def _color(x, y):
    sx, sy, sr = STAR
    if (x - sx) ** 2 + (y - sy) ** 2 <= sr * sr:
        return (242, 201, 107)
    if any(_in_tri(x, y, t) for t in TIERS):
        return (63, 155, 106)
    if TRUNK[0] <= x <= TRUNK[2] and TRUNK[1] <= y <= TRUNK[3]:
        return (122, 90, 58)
    return tuple(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * y for i in range(3))


def png(size=180, ss=2):
    rows = []
    for py in range(size):
        row = bytearray([0])
        for px in range(size):
            acc, cov = [0.0, 0.0, 0.0], 0
            for sy in range(ss):
                for sx in range(ss):
                    x, y = (px + (sx + 0.5) / ss) / size, (py + (sy + 0.5) / ss) / size
                    if not _in_round_square(x, y):
                        continue
                    c = _color(x, y)
                    acc = [acc[i] + c[i] for i in range(3)]
                    cov += 1
            if cov == 0:
                row += bytes([0, 0, 0, 0])
            else:
                row += bytes([int(acc[0] / cov), int(acc[1] / cov), int(acc[2] / cov), int(round(255.0 * cov / (ss * ss)))])
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(kind, data):
        c = struct.pack(">I", len(data)) + kind + data
        return c + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
