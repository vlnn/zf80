"""The raytracer of examples/raytracer worked in Python, cell for cell as
LANGUAGE.md defines the words, to say what picture the program should
draw. It takes none of the program's short cuts: a product is a product,
a division a division, and a sphere is tried for every ray."""

import struct
import zlib
from functools import cache

MASK = 0xFFFF
SIGN = 0x8000

DEPTH = 256
SLACK = 8
SPHERES = ((-30, -20, 210, 40), (45, -38, 165, 22))
SPHERE_IDS = (1, 19)
LIGHT = (-32, 45, -32)
LIGHT_LENGTH = 64
AMBIENT = 6
FLOOR_DROP = 60
TILE = 64
TILE_SHIFT = 8192
LIGHT_TILE, DARK_TILE = 60, 20
SHADOW_DIMMING = 4
HAZE_FROM, HAZE = 800, 40
REACH = 128
SKY, GROUND_IDS = 0, 64
SKY_FADE = 2

COLUMNS, BANDS = 128, 96
BLOCK_PIXELS = 2
MIDDLE_COLUMN, MIDDLE_LINE = 128, 96
SPACING = 4
RIM_ACROSS, RIM_DOWN = 254, 253

LINES, BYTES_ACROSS = 192, 32
WHITE_ON_BLACK = 7
PICTURE_SCALE = 3
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

BAYER = (
    0, 32, 8, 40, 2, 34, 10, 42,
    48, 16, 56, 24, 50, 18, 58, 26,
    12, 44, 4, 36, 14, 46, 6, 38,
    60, 28, 52, 20, 62, 30, 54, 22,
    3, 35, 11, 43, 1, 33, 9, 41,
    51, 19, 59, 27, 49, 17, 57, 25,
    15, 47, 7, 39, 13, 45, 5, 37,
    63, 31, 55, 23, 61, 29, 53, 21,
)  # fmt: skip


def cell(n):
    return n & MASK


def signed(n):
    n &= MASK
    return n - 0x10000 if n & SIGN else n


def times(a, b):
    return cell(a * b)


def divided(a, b):
    a, b = signed(a), signed(b)
    quotient = abs(a) // abs(b)
    return cell(quotient if (a < 0) == (b < 0) else -quotient)


def floored(n, d):
    return cell(cell(n + SIGN) // d - SIGN // d)


def squared(n):
    return times(n, n)


def root_step(n, root, square):
    if n < cell(root + square):
        return n, root >> 1
    return cell(n - cell(root + square)), cell((root >> 1) + square)


def root(n):
    result = 0
    for shift in range(14, -1, -2):
        n, result = root_step(n, result, 1 << shift)
    return result


class Ray:
    def __init__(self, across, band):
        self.dx = cell(across * BLOCK_PIXELS + 1 - MIDDLE_COLUMN)
        self.dy = cell(MIDDLE_LINE - (band * BLOCK_PIXELS + 1))
        self.slant2 = cell(cell(squared(self.dx) + squared(self.dy)) // DEPTH + DEPTH)

    def per_depth(self, n):
        return floored(n, DEPTH)

    def place(self, t):
        return self.per_depth(times(t, self.dx)), self.per_depth(times(t, self.dy)), t


def toward(ray, sphere):
    cx, cy, cz, _ = sphere
    return cell(ray.per_depth(cell(times(cx, ray.dx) + times(cy, ray.dy))) + cz)


def closest(ray, sphere):
    b = toward(ray, sphere)
    return times(b, DEPTH) // ray.slant2 if signed(b) > 0 else 0


def apart2(ray, sphere, t):
    cx, cy, cz, _ = sphere
    x, y, z = ray.place(t)
    return cell(squared(cx - x) + squared(cy - y) + squared(cz - z))


def half_chord(ray, n):
    return root(times(n, DEPTH // SLACK) // (ray.slant2 // SLACK))


def hit(ray, sphere):
    t = closest(ray, sphere)
    if t == 0:
        return 0
    apart, reach = apart2(ray, sphere, t), squared(sphere[3])
    return 0 if reach < apart else cell(t - half_chord(ray, cell(reach - apart)))


def toward_light(x, y, z):
    return cell(sum(times(part, light) for part, light in zip((x, y, z), LIGHT)))


def glow(ray, sphere, t):
    cx, cy, cz, radius = sphere
    x, y, z = ray.place(t)
    facing = divided(toward_light(cell(x - cx), cell(y - cy), cell(z - cz)), radius)
    return cell(max(signed(facing), AMBIENT))


def near(n):
    return abs(signed(n)) < REACH


def beside2(along, x, y, z):
    steps = (floored(times(along, light), LIGHT_LENGTH) for light in LIGHT)
    return cell(sum(squared(part - step) for part, step in zip((x, y, z), steps)))


def occludes(x, y, z, radius):
    if not (near(x) and near(z)):
        return False
    along = floored(toward_light(x, y, z), LIGHT_LENGTH)
    return signed(along) > 0 and beside2(along, x, y, z) < squared(radius)


def in_shadow(x, z):
    return any(
        occludes(cell(cx - x), cell(cy + FLOOR_DROP), cell(cz - z), radius)
        for cx, cy, cz, radius in SPHERES
    )


def tile(x, z):
    return LIGHT_TILE if ((z // TILE) ^ (cell(x + TILE_SHIFT) // TILE)) & 1 else DARK_TILE


def floor(ray):
    z = times(FLOOR_DROP, DEPTH) // cell(-ray.dy)
    if z >= HAZE_FROM:
        return HAZE
    x = divided(times(FLOOR_DROP, ray.dx), cell(-ray.dy))
    return tile(x, z) // SHADOW_DIMMING if in_shadow(x, z) else tile(x, z)


def nearest_sphere(ray):
    nearest, nearest_t = None, MASK
    for index, sphere in enumerate(SPHERES):
        t = hit(ray, sphere)
        if signed(t) > 0 and t < nearest_t:
            nearest, nearest_t = index, t
    return nearest, nearest_t


def cast(across, band):
    """What the block shows and how bright it is, as the two bytes the program keeps."""
    ray = Ray(across, band)
    nearest, t = nearest_sphere(ray)
    if nearest is not None:
        return SPHERE_IDS[nearest], glow(ray, SPHERES[nearest], t) & 0xFF
    if signed(ray.dy) < 0:
        lum = floor(ray)
        return lum + GROUND_IDS, lum
    return SKY, ray.dy // SKY_FADE


def band_in_full(band):
    return [cast(across, band) for across in range(COLUMNS)], COLUMNS


def band_in_spans(band):
    blocks, traced = {}, []

    def trace(across):
        traced.append(across)
        blocks[across] = cast(across, band)

    def halfway_between(left, right):
        (shown, left_lum), (_, right_lum) = blocks[left], blocks[right]
        return shown, (left_lum + right_lum) // 2

    def fill(left, right):
        if right - left < 2:
            return
        middle = (left + right) // 2
        if blocks[left][0] == blocks[right][0]:
            blocks[middle] = halfway_between(left, right)
        else:
            trace(middle)
        fill(left, middle)
        fill(middle, right)

    trace(0)
    for left in range(0, COLUMNS, SPACING):
        right = min(left + SPACING, COLUMNS - 1)
        trace(right)
        fill(left, right)
    return [blocks[across] for across in range(COLUMNS)], len(traced)


@cache
def grid(in_spans=True):
    """Every band, and the rays it took."""
    bands = [band_in_spans(band) if in_spans else band_in_full(band) for band in range(BANDS)]
    return [blocks for blocks, _ in bands], sum(rays for _, rays in bands)


def shows(blocks, across, band):
    if not 0 <= across < COLUMNS:
        return RIM_DOWN
    if not 0 <= band < BANDS:
        return RIM_ACROSS
    return blocks[band][across][0]


def on_edge(blocks, across, band):
    upright = shows(blocks, across, band - 1) == shows(blocks, across, band + 1)
    level = shows(blocks, across - 1, band) == shows(blocks, across + 1, band)
    return not (upright or level)


def corner(blocks, across, band, upright_band, level_across):
    """The block a corner pixel takes its brightness from."""
    same = shows(blocks, across, upright_band) == shows(blocks, level_across, band)
    return (across, upright_band) if on_edge(blocks, across, band) and same else (across, band)


def lit(blocks, block, col, line):
    across, band = block
    return int(BAYER[(line & 7) * 8 + (col & 7)] < blocks[band][across][1])


def pair(blocks, across, line):
    band, col = line // BLOCK_PIXELS, across * BLOCK_PIXELS
    upright_band = band + 1 if line & 1 else band - 1
    left = lit(blocks, corner(blocks, across, band, upright_band, across - 1), col, line)
    right = lit(blocks, corner(blocks, across, band, upright_band, across + 1), col + 1, line)
    return left * 2 + right


def line_byte(blocks, column, line):
    byte = 0
    for across in range(column * 4, column * 4 + 4):
        byte = byte * 4 + pair(blocks, across, line)
    return byte


def lines(in_spans=True):
    """The picture as its 192 lines of 32 bytes, top to bottom."""
    blocks, _ = grid(in_spans)
    return [bytes(line_byte(blocks, column, line) for column in range(BYTES_ACROSS)) for line in range(LINES)]


def line_address(line):
    cell_row = line // 8
    return (cell_row & 24) * 256 + (cell_row & 7) * 32 + (line & 7) * 256


def screen(in_spans=True):
    """The picture as the Spectrum keeps it from #4000: pixels, then colours."""
    pixels = bytearray(LINES * BYTES_ACROSS)
    for line, content in enumerate(lines(in_spans)):
        pixels[line_address(line) : line_address(line) + BYTES_ACROSS] = content
    return bytes(pixels) + bytes([WHITE_ON_BLACK]) * (BYTES_ACROSS * LINES // 8)


def pixels_apart(one, other):
    return sum(bin(a ^ b).count("1") for a, b in zip(one[: LINES * BYTES_ACROSS], other[: LINES * BYTES_ACROSS]))


def widened(content, scale):
    bits = "".join(bit * scale for byte in content for bit in f"{byte:08b}")
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def png_chunk(kind, content):
    return struct.pack(">I", len(content)) + kind + content + struct.pack(">I", zlib.crc32(kind + content))


def png(in_spans=True, scale=PICTURE_SCALE):
    """The picture as a one-bit PNG, each pixel `scale` across and down."""
    rows = b"".join((b"\0" + widened(content, scale)) * scale for content in lines(in_spans))
    header = struct.pack(">IIBBBBB", BYTES_ACROSS * 8 * scale, LINES * scale, 1, 0, 0, 0, 0)
    return PNG_SIGNATURE + png_chunk(b"IHDR", header) + png_chunk(b"IDAT", zlib.compress(rows, 9)) + png_chunk(b"IEND", b"")


def png_rows(data):
    """What a PNG's pixels are before they are packed, whatever packed them."""
    packed, at = b"", len(PNG_SIGNATURE)
    while at < len(data):
        (length,), kind = struct.unpack(">I", data[at : at + 4]), data[at + 4 : at + 8]
        if kind == b"IDAT":
            packed += data[at + 8 : at + 8 + length]
        at += length + 12
    return zlib.decompress(packed)
