"""The cube of examples/retrocube worked in Python, number for number as
LANGUAGE.md defines the words, to say what each picture should be. It
takes none of the program's short cuts: a ray is tried against all six
faces, the depth at which it meets each is worked out as a fraction, and
the nearest face wins, as in the C original; of two as near, the first."""

import struct
from fractions import Fraction
from functools import cache
from math import pi, sin
from random import Random

MASK = 0xFFFF
SIGN = 0x8000

TURN = 0x10000
QUARTER = TURN // 4
SINE_UNIT = 256
SINE_STEPS = 64
SINES = tuple(round(SINE_UNIT * sin(pi / 2 * k / SINE_STEPS)) for k in range(SINE_STEPS + 1))

HALF_SIDE = 48
AT_REST = ((HALF_SIDE, 0, 0), (0, HALF_SIDE, 0), (0, 0, HALF_SIDE))

SWING = 163
SWAY_RATE = 10
REACH_X, LEAD_X = 37, 8344
RATE_Y, LEAD_Y = 13, 15646
RATE_Z, LEAD_Z = 17, 22947
HAND_PACE = 320

COLUMNS, ROWS = 32, 24
CELL_PIXELS = 8
CENTRE_X, CENTRE_Y = 128, 96
BLANK = " "
WHITE_ON_BLACK = 7
LINE_BELOW = 256

PICTURES_BY_CHANCE = 300
CHANCE_SEED = 1
GIF_SCALE = 2
GIF_HUNDREDTHS_A_PICTURE = 30
GIF_COLOURS = bytes([0, 0, 0, 215, 215, 215])
GIF_CODE_BITS = 2
GIF_WIDEST_CODE = 12
GIF_BLOCK = 255

# The six characters as the README's picture has them, a byte for each
# line of eight pixels. They were drawn for the picture: the shapes the
# machine draws are in its ROM, which is not in this repository.
SHAPES = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
    "~": (0x00, 0x00, 0x32, 0x4C, 0x00, 0x00, 0x00, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00),
    "=": (0x00, 0x00, 0x7E, 0x00, 0x7E, 0x00, 0x00, 0x00),
    "@": (0x3C, 0x42, 0x5A, 0x56, 0x5C, 0x40, 0x3C, 0x00),
    "%": (0x62, 0x64, 0x08, 0x10, 0x26, 0x46, 0x00, 0x00),
    "|": (0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x08, 0x00),
}

# A face is the arm it is at the end of, the end it is at, and its
# character.
FACES = ((0, 1, "@"), (0, -1, "."), (1, 1, "%"), (1, -1, "|"), (2, 1, "="), (2, -1, "~"))


def cell(n):
    return n & MASK


def signed(n):
    n &= MASK
    return n - TURN if n & SIGN else n


def sine(angle):
    """In 256ths, of an angle of which 65536 are a full turn."""
    half = angle & (TURN // 2 - 1)
    rising = half if half <= QUARTER else TURN // 2 - half
    k, part = divmod(rising, SINE_UNIT)
    upper = SINES[min(k + 1, SINE_STEPS)]
    between = SINES[k] + ((upper - SINES[k]) * part + SINE_UNIT // 2) // SINE_UNIT
    return -between if angle & (TURN // 2) else between


def cosine(angle):
    return sine(cell(angle + QUARTER))


def angles_at(frame):
    """The three angles the cube is turned by, `frame` fiftieths of a second in."""
    sway = cell(frame * SWAY_RATE)
    about_x = cell(SWING * sine(cell(REACH_X * sine(sway) + LEAD_X)))
    about_y = cell(SWING * sine(cell(frame * RATE_Y + LEAD_Y)))
    about_z = cell(SWING * sine(cell(frame * RATE_Z + LEAD_Z)))
    return about_x, about_y, about_z


def whole(n):
    """So many 256ths, to the nearest whole."""
    return (n + SINE_UNIT // 2) // SINE_UNIT


def turned(u, v, angle):
    c, s = cosine(angle), sine(angle)
    return whole(u * c - v * s), whole(u * s + v * c)


def steered(angle, frames_gone, way):
    """An angle turned by hand: a key held for so many frames turns it one way."""
    return cell(angle + frames_gone * HAND_PACE * way)


def arm_turned(arm, about_x, about_y, about_z, tip, swivel):
    """Swung about x, y and z, then turned by hand: swivelled about y and
    tipped about x."""
    x, y, z = arm
    y, z = turned(y, z, about_x)
    z, x = turned(z, x, about_y)
    x, y = turned(x, y, about_z)
    z, x = turned(z, x, swivel)
    y, z = turned(y, z, tip)
    return x, y, z


@cache
def arms(about_x, about_y, about_z, tip=0, swivel=0):
    """The ways from the cube's centre to the middles of three of its faces."""
    return tuple(arm_turned(arm, about_x, about_y, about_z, tip, swivel) for arm in AT_REST)


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def toward_the_eye(axis, end, the_arms):
    """Whether it is the face at that end of an arm that is turned toward
    the eye. Of two seen edge on, which cover nothing, it is the one at
    the arm's own end."""
    area = cross(the_arms[(axis + 1) % 3], the_arms[(axis + 2) % 3])
    return end == (1 if area >= 0 else -1)


def depth_in_face(point, face, the_arms):
    """How near the eye the ray through `point` meets the face, or None.
    A ray exactly along an edge meets the face when it and the face on the
    other side of the edge are both turned toward the eye: such an edge is
    seen as one of the two, and an edge on the cube's outline is not seen."""
    axis, end, _ = face
    one, other = (axis + 1) % 3, (axis + 2) % 3
    area = cross(the_arms[one], the_arms[other])
    if area == 0:
        return None
    out = the_arms[axis]
    from_middle = (point[0] - end * out[0], point[1] - end * out[1])
    along = {
        one: Fraction(cross(from_middle, the_arms[other]), area),
        other: Fraction(cross(the_arms[one], from_middle), area),
    }

    def within(arm):
        if abs(along[arm]) != 1:
            return abs(along[arm]) < 1
        return toward_the_eye(axis, end, the_arms) and toward_the_eye(arm, int(along[arm]), the_arms)

    if within(one) and within(other):
        return end * out[2] + along[one] * the_arms[one][2] + along[other] * the_arms[other][2]
    return None


def point_of(col, row):
    """Where the ray through the middle of a cell is, from the cube's centre."""
    return col * CELL_PIXELS + CELL_PIXELS // 2 - CENTRE_X, row * CELL_PIXELS + CELL_PIXELS // 2 - CENTRE_Y


def cast(col, row, the_arms):
    shown, nearest = BLANK, None
    for face in FACES:
        depth = depth_in_face(point_of(col, row), face, the_arms)
        if depth is not None and (nearest is None or depth > nearest):
            shown, nearest = face[2], depth
    return shown


@cache
def picture_turned(about_x, about_y, about_z, tip=0, swivel=0):
    the_arms = arms(about_x, about_y, about_z, tip, swivel)
    return tuple("".join(cast(col, row, the_arms) for col in range(COLUMNS)) for row in range(ROWS))


def picture(frame, tip=0, swivel=0):
    """The 24 rows of 32 characters shown for a moment, with the cube
    turned so far by hand."""
    return picture_turned(*angles_at(frame), tip, swivel)


def cell_top(row, col):
    return (row & 24) * 256 + (row & 7) * 32 + col


def screen(rows, font):
    """The rows as the Spectrum keeps them from #4000: pixels, then colours.
    Character c of the font is the eight bytes from 8 c on."""
    pixels = bytearray(COLUMNS * ROWS * CELL_PIXELS)
    for row, content in enumerate(rows):
        for col, char in enumerate(content):
            shape = font[ord(char) * CELL_PIXELS :][:CELL_PIXELS]
            top = cell_top(row, col)
            pixels[top : top + CELL_PIXELS * LINE_BELOW : LINE_BELOW] = shape
    return bytes(pixels) + bytes([WHITE_ON_BLACK]) * (COLUMNS * ROWS)


def moments_by_chance(count=PICTURES_BY_CHANCE):
    """So many moments drawn by chance, each a frame and how far the cube
    is tipped and swivelled by hand: every other one not at all. Only
    random() is asked, whose numbers for a seed the library promises to keep."""
    chance = Random(CHANCE_SEED)

    def angle():
        return int(chance.random() * TURN)

    return [(angle(), angle(), angle()) if n % 2 else (angle(), 0, 0) for n in range(count)]


@cache
def shape_line(char, line, scale):
    """A line of a character's pixels, a byte for each: 0 is paper and 1 ink."""
    return bytes(SHAPES[char][line] >> bit & 1 for bit in range(7, -1, -1) for _ in range(scale))


def gif_frame(rows, scale=GIF_SCALE):
    """A picture as a byte for each pixel, line after line."""
    return b"".join(
        b"".join(shape_line(char, line, scale) for char in content) * scale
        for content in rows
        for line in range(CELL_PIXELS)
    )


def gif_blocks(content):
    cut = [content[at : at + GIF_BLOCK] for at in range(0, len(content), GIF_BLOCK)]
    return b"".join(bytes([len(block)]) + block for block in cut) + b"\0"


def gif_packed(pixels):
    """Pixels packed as a GIF packs them: each code stands for a run of
    pixels met before, and is written in as few bits as the codes so far need."""
    clear, end = 1 << GIF_CODE_BITS, (1 << GIF_CODE_BITS) + 1
    bits = written = 0
    packed = bytearray()

    def write(code, width):
        nonlocal bits, written
        bits |= code << written
        written += width
        while written >= 8:
            packed.append(bits & 0xFF)
            bits >>= 8
            written -= 8

    runs, width = {}, GIF_CODE_BITS + 1
    write(clear, width)
    run = pixels[0]
    for pixel in pixels[1:]:
        longer = runs.get((run, pixel))
        if longer is not None:
            run = longer
            continue
        write(run, width)
        new = end + 1 + len(runs)
        runs[run, pixel] = new
        if new == 1 << width and width < GIF_WIDEST_CODE:
            width += 1
        elif new == (1 << GIF_WIDEST_CODE) - 1:
            write(clear, width)
            runs, width = {}, GIF_CODE_BITS + 1
        run = pixel
    write(run, width)
    write(end, width)
    write(0, 7)
    return bytes(packed)


def gif(moments=None, scale=GIF_SCALE):
    """The pictures of those moments, one after another for ever, as a GIF
    of two colours with each pixel `scale` across and down."""
    moments = moments_by_chance() if moments is None else moments
    across, down = COLUMNS * CELL_PIXELS * scale, ROWS * CELL_PIXELS * scale
    header = b"GIF89a" + struct.pack("<HHBBB", across, down, 0x80, 0, 0) + GIF_COLOURS
    for_ever = b"\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00"
    held = b"\x21\xf9\x04\x00" + struct.pack("<H", GIF_HUNDREDTHS_A_PICTURE) + b"\x00\x00"
    place = b"\x2c" + struct.pack("<HHHHB", 0, 0, across, down, 0)
    frames = b"".join(
        held + place + bytes([GIF_CODE_BITS]) + gif_blocks(gif_packed(gif_frame(picture(*moment), scale)))
        for moment in moments
    )
    return header + for_ever + frames + b"\x3b"


def gif_unpacked(packed):
    """The pixels that `packed` stands for, whatever packed them."""
    clear, end = 1 << GIF_CODE_BITS, (1 << GIF_CODE_BITS) + 1
    pixels = bytearray()
    bits = held = at = 0
    width, runs, last = GIF_CODE_BITS + 1, [], None
    while True:
        while held < width:
            bits |= packed[at] << held
            held += 8
            at += 1
        code, bits, held = bits & ((1 << width) - 1), bits >> width, held - width
        if code == end:
            return bytes(pixels)
        if code == clear:
            runs = [bytes([pixel]) for pixel in range(clear)] + [b"", b""]
            width, last = GIF_CODE_BITS + 1, None
            continue
        run = runs[code] if code < len(runs) else last + last[:1]
        pixels += run
        if last is not None and len(runs) < 1 << GIF_WIDEST_CODE:
            runs.append(last + run[:1])
            if len(runs) == 1 << width and width < GIF_WIDEST_CODE:
                width += 1
        last = run


def gif_pictures(data):
    """Each picture of a GIF as its size and its packed pixels, not yet unpacked."""
    at = 13 + (3 * (2 << (data[10] & 7)) if data[10] & 0x80 else 0)
    pictures = []

    def blocks():
        nonlocal at
        content = b""
        while data[at]:
            content += data[at + 1 : at + 1 + data[at]]
            at += 1 + data[at]
        at += 1
        return content

    while data[at] != 0x3B:
        if data[at] == 0x21:
            at += 2
            blocks()
            continue
        across, down = struct.unpack("<HH", data[at + 5 : at + 9])
        at += 11
        pictures.append((across, down, blocks()))
    return pictures
