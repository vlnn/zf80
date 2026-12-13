"""The cube of examples/retrocube worked in Python, number for number as
LANGUAGE.md defines the words, to say what each picture should be. It
takes none of the program's short cuts: a ray is tried against all six
faces, the depth at which it meets each is worked out as a fraction, and
the nearest face wins, as in the C original; of two as near, the first."""

from fractions import Fraction
from functools import cache
from math import pi, sin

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
