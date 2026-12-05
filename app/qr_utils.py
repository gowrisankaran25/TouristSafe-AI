"""Pure-Python ISO/IEC 18004 QR Code (Byte mode, ECC-L) SVG & PNG generator.

Requires no external QR library and works completely offline on Windows/Linux/macOS.
"""
from __future__ import annotations

# GF(256) with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11d)
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        root = _EXP[i]
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ecc_len: int) -> list[int]:
    gen = _rs_generator(ecc_len)
    res = list(data) + [0] * ecc_len
    for i in range(len(data)):
        factor = res[i]
        if factor != 0:
            for j, g in enumerate(gen):
                res[i + j] ^= _gf_mul(g, factor)
    return res[len(data):]


# Version specs for ECC-L (1..6): (size, total_data_codewords, ecc_per_block, num_blocks, align_centers)
_SPECS = {
    1: (21, 19, 7, 1, []),
    2: (25, 34, 10, 1, [6, 18]),
    3: (29, 55, 15, 1, [6, 22]),
    4: (33, 80, 20, 1, [6, 26]),
    5: (37, 108, 26, 1, [6, 30]),
    6: (41, 136, 18, 2, [6, 34]),
}


def _select_version(byte_len: int) -> int:
    for v, (_, cap, _, _, _) in _SPECS.items():
        # Byte mode overhead: 4 bits mode + 8 bits len + 4 bits terminator = 2 bytes max
        if byte_len + 2 <= cap:
            return v
    raise ValueError("QR payload too long for versions 1-6")


def _encode_codewords(payload: bytes, version: int) -> list[int]:
    _, data_cap, ecc_len, blocks, _ = _SPECS[version]
    bits: list[int] = []

    def push(val: int, width: int):
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8)
    for b in payload:
        push(b, 8)
    rem = data_cap * 8 - len(bits)
    push(0, min(4, max(0, rem)))
    while len(bits) % 8 != 0:
        bits.append(0)
    data_bytes = [
        sum(bits[i + j] << (7 - j) for j in range(8))
        for i in range(0, len(bits), 8)
    ]
    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(data_bytes) < data_cap:
        data_bytes.append(pad_bytes[idx % 2])
        idx += 1

    block_size = data_cap // blocks
    data_blocks = [data_bytes[i * block_size:(i + 1) * block_size] for i in range(blocks)]
    ecc_blocks = [_rs_remainder(b, ecc_len) for b in data_blocks]

    interleaved: list[int] = []
    for i in range(block_size):
        for b in data_blocks:
            interleaved.append(b[i])
    for i in range(ecc_len):
        for eb in ecc_blocks:
            interleaved.append(eb[i])
    return interleaved


def _build_matrix(payload: bytes) -> list[list[int]]:
    version = _select_version(len(payload))
    size, _, _, _, align = _SPECS[version]
    codewords = _encode_codewords(payload, version)

    grid: list[list[int | None]] = [[None] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: int, is_func: bool = True):
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = is_func

    def place_finder(r0: int, c0: int):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_mod(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    set_mod(r, c, 1)
                else:
                    set_mod(r, c, 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    for i in range(8, size - 8):
        set_mod(6, i, 1 if i % 2 == 0 else 0)
        set_mod(i, 6, 1 if i % 2 == 0 else 0)

    if align:
        for r0 in align:
            for c0 in align:
                if (r0 < 9 and c0 < 9) or (r0 < 9 and c0 > size - 10) or (r0 > size - 10 and c0 < 9):
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
                        set_mod(r0 + dr, c0 + dc, val)

    # Dark module & format info placeholders
    set_mod(4 * version + 9, 8, 1)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        if i < 7:
            reserved[size - 1 - i][8] = True

    # Place data bits
    bitstream: list[int] = []
    for cw in codewords:
        for s in range(7, -1, -1):
            bitstream.append((cw >> s) & 1)

    b_idx = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    bit = bitstream[b_idx] if b_idx < len(bitstream) else 0
                    b_idx += 1
                    # Mask pattern 0: (row + col) % 2 == 0
                    if (row + c) % 2 == 0:
                        bit ^= 1
                    grid[row][c] = bit
        col -= 2
        up = not up

    # Format info for ECC-L (01) + Mask 0 (000) -> 15-bit BCH + XOR 0x5412 = 0b111011111000100
    fmt = 0b111011111000100
    fmt_bits = [(fmt >> i) & 1 for i in range(14, -1, -1)]
    coords1 = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    coords2 = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8), (size - 6, 8), (size - 7, 8),
               (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
    for i in range(15):
        r1, c1 = coords1[i]
        r2, c2 = coords2[i]
        grid[r1][c1] = fmt_bits[i]
        grid[r2][c2] = fmt_bits[i]

    return [[int(cell or 0) for cell in row] for row in grid]


def generate_qr_svg(text: str, module_px: int = 6, border: int = 3) -> str:
    """Render an SVG QR code string for the given short text/URL."""
    matrix = _build_matrix(text.encode("utf-8"))
    n = len(matrix)
    dim = (n + 2 * border) * module_px
    rects = []
    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                x = (c + border) * module_px
                y = (r + border) * module_px
                rects.append(f'<rect x="{x}" y="{y}" width="{module_px}" height="{module_px}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="100%" height="100%" role="img" aria-label="TouristSafe QR Code">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff" rx="8"/>'
        f'<g fill="#0f172a">{"".join(rects)}</g></svg>'
    )
