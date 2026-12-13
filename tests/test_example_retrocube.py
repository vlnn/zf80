"""The cube of examples/retrocube, against a model of it in Python that
takes none of its short cuts. examples/retrocube/README.md says what each
short cut is."""

import os
from functools import cache
from math import pi, sin
from pathlib import Path
from random import Random

import pytest

import retrocube_model as model
from zf80.compiler import compile_source
from zf80.harness import Run, run_for, run_image
from zf80.instructions import Assembly
from zf80.machines import SPECTRUM_48K

SOURCE = Path(__file__).parent.parent / "examples" / "retrocube" / "retrocube.zf"
PICTURE = SOURCE.with_suffix(".gif")

BUILT_IN_FULL = pytest.mark.skipif(
    not os.environ.get("ZF80_EXAMPLES"),
    reason="set ZF80_EXAMPLES=1 to build the cube, which takes minutes",
)

FONT_AT = 0x3C00
SCREEN = slice(0x4000, 0x5B00)
FRAME = SPECTRUM_48K.frame_ticks
TICK_BUDGET = 100_000_000

ARM_CELLS = 8
X_NOW, Y_NOW, FACING = 5, 6, 7

FRAMES_APART = (0, 400, 1500, 3000, 1542, 54615, 58510)
LEANT = (1542, 9000, 52000)

# A key is the high byte of its half row's port and its bit there.
KEYS = {"Q": (0xFB, 0x01), "A": (0xFD, 0x01), "O": (0xDF, 0x02), "P": (0xDF, 0x01)}
NO_KEY = 0xFF
FRAMES_WATCHED = 100
FACE_CHARACTERS = {character for _, _, character in model.FACES}
EVERY_TENTH = range(0, model.PICTURES_BY_CHANCE, 10)


def stand_in_font() -> bytes:
    """What the ROM has at #3C00, near enough: nothing for a space and the
    characters below it, and a shape of its own for every other character."""
    return bytes(
        (char * 7 + line * 13) % 251 + 1 if char > ord(model.BLANK) else 0
        for char in range(128)
        for line in range(model.CELL_PIXELS)
    )


def program_with(main: str) -> str:
    """The example's modules, with a main of the test's own."""
    return f"include motion.zf\ninclude hand.zf\ninclude cube.zf\ninclude picture.zf\n{main}"


def keyboard(held: str):
    """The port of a keyboard with those keys held down: a held key's bit is 0."""

    def read(port: int) -> int:
        down = sum(bit for row, bit in map(KEYS.get, held) if row == port >> 8)
        return NO_KEY & ~down

    return read


def built(main: str) -> Assembly:
    return compile_source(program_with(main), path=SOURCE)


def left_by(main: str) -> int:
    assembly = built(main)
    return run_image(assembly.image, assembly.org).registers.hl


def under_the_font(assembly: Assembly) -> bytes:
    font = stand_in_font()
    return font + bytes(assembly.org - FONT_AT - len(font)) + assembly.image


def shown_after(main: str) -> bytes:
    assembly = built(main)
    run = run_image(under_the_font(assembly), FONT_AT, entry=assembly.org, tick_budget=TICK_BUDGET)
    return run.memory[SCREEN]


def showing(frames: tuple[int, ...], leant: tuple[int, int, int]) -> str:
    """A main that shows the cube as it is at each of the frames, and then
    at a frame with the cube turned by hand as well. The word that shows
    one is kept a call: written out for every frame, it makes a main that
    the compiler takes many minutes over."""
    shows = "  ".join(f"{frame} shown-at" for frame in frames)
    frame, tip, swivel = leant
    return (
        ": shown-at ( frame -- ) motion.angles cube.turn picture.show ; noinline\n"
        f": main ( -- ) picture.init  {shows}  {tip} {swivel} cube.lean  {frame} shown-at ;"
    )


def characters_on(run: Run) -> list[str]:
    """The screen read back as 24 rows of 32 characters, by their shapes."""
    font = stand_in_font()
    shapes = {
        font[char * model.CELL_PIXELS :][: model.CELL_PIXELS]: chr(char)
        for char in map(ord, FACE_CHARACTERS | {model.BLANK})
    }
    pixels = run.memory[SCREEN]

    def character(row: int, col: int) -> str:
        top = model.cell_top(row, col)
        shape = pixels[top : top + model.CELL_PIXELS * model.LINE_BELOW : model.LINE_BELOW]
        return shapes.get(shape, "?")

    return ["".join(character(row, col) for col in range(model.COLUMNS)) for row in range(model.ROWS)]


@cache
def pictures_in_the_readme() -> list[tuple[int, int, bytes]]:
    return model.gif_pictures(PICTURE.read_bytes())


def noise(length: int) -> bytes:
    chance = Random(length)
    return bytes(chance.random() < 0.5 for _ in range(length))


@pytest.mark.parametrize(
    "pixels",
    [
        bytes(1),
        bytes([1]),
        bytes(100_000),
        bytes([0, 1]) * 5_000,
        noise(10),
        noise(100_000),
        model.gif_frame(model.picture_turned(0, 0, 0)),
    ],
    ids=["one of paper", "one of ink", "paper", "stripes", "a little noise", "noise past 4096 codes", "a picture"],
)
def test_the_model_unpacks_the_pixels_it_packs(pixels):
    unpacked = model.gif_unpacked(model.gif_packed(pixels))

    assert unpacked == pixels, (
        f"{len(pixels)} pixels packed as a GIF packs them should unpack to the same pixels; "
        f"{len(unpacked)} came back"
    )


def test_the_picture_in_the_readme_has_a_picture_for_every_moment_by_chance():
    sizes = {(across, down) for across, down, _ in pictures_in_the_readme()}
    side = model.CELL_PIXELS * model.GIF_SCALE

    assert len(pictures_in_the_readme()) == model.PICTURES_BY_CHANCE, (
        f"retrocube.gif should hold {model.PICTURES_BY_CHANCE} pictures, one for each of the "
        "model's moments drawn by chance"
    )
    assert sizes == {(model.COLUMNS * side, model.ROWS * side)}, (
        f"and each should be the whole screen, each pixel {model.GIF_SCALE} across and down"
    )


def picture_in_the_readme_is_the_models(n: int) -> None:
    _, _, packed = pictures_in_the_readme()[n]
    frame, tip, swivel = model.moments_by_chance()[n]

    assert model.gif_unpacked(packed) == model.gif_frame(model.picture(frame, tip, swivel)), (
        f"picture {n} of retrocube.gif should be the cube as the model draws it at frame "
        f"{frame}, tipped {tip} and swivelled {swivel} by hand, in the shapes the model "
        "has for the six characters"
    )


@pytest.mark.parametrize("n", EVERY_TENTH)
def test_every_tenth_picture_in_the_readme_is_the_one_the_model_draws(n):
    picture_in_the_readme_is_the_models(n)


@BUILT_IN_FULL
@pytest.mark.parametrize("n", sorted(set(range(model.PICTURES_BY_CHANCE)) - set(EVERY_TENTH)))
def test_every_other_picture_in_the_readme_is_the_one_the_model_draws(n):
    picture_in_the_readme_is_the_models(n)


@pytest.mark.parametrize("angle", range(0, model.TURN, model.TURN // 64))
def test_the_models_sine_is_the_true_one_to_a_256th(angle):
    true = model.SINE_UNIT * sin(2 * pi * angle / model.TURN)

    assert abs(model.sine(angle) - true) <= 1, (
        f"the sine of {angle} of the 65536 in a turn should be within a 256th "
        f"of the true {true:.2f}; the model has {model.sine(angle)}"
    )


@pytest.mark.parametrize("angle", [0, 1, 255, 256, 300, 16383, 16384, 16385, 30000, 32767, 32768, 32769, 49152, 65535])
def test_a_sine_is_the_models(angle):
    left = left_by(f": main ( -- n ) {angle} angle.sine ;")

    assert left == model.cell(model.sine(angle)), (
        f"{angle} angle.sine should leave {model.sine(angle)}, the sine between "
        f"two entries of the table shared out evenly; it left {model.signed(left)}"
    )


@pytest.mark.parametrize("n", [0, 127, 128, 129, 12288, -1, -127, -128, -129, -12288])
def test_256ths_are_rounded_to_the_nearest_whole_of_either_sign(n):
    left = left_by(f": main ( -- n ) {n} angle.whole ;")

    assert left == model.cell(model.whole(n)), (
        f"{n} angle.whole should leave {model.whole(n)}, the nearest whole number "
        f"of 256ths; it left {model.signed(left)}"
    )


@pytest.mark.parametrize("frame", [0, 1, 400, 1542, 30000, 65535])
@pytest.mark.parametrize(
    "axis, kept",
    [(0, "drop drop"), (1, "drop nip"), (2, "nip nip")],
    ids=["about-x", "about-y", "about-z"],
)
def test_the_cube_swings_as_the_model_says(frame, axis, kept):
    left = left_by(f": main ( -- angle ) {frame} motion.angles {kept} ;")

    assert left == model.angles_at(frame)[axis], (
        f"at frame {frame} the angle about axis {axis} should be "
        f"{model.angles_at(frame)[axis]} of the 65536 in a turn; motion.angles left {left}"
    )


@pytest.mark.parametrize(
    "held, tip, swivel",
    [
        ("", 0, 0),
        ("Q", 1, 0),
        ("A", -1, 0),
        ("P", 0, 1),
        ("O", 0, -1),
        ("QP", 1, 1),
        ("AO", -1, -1),
        ("QA", 0, 0),
        ("OP", 0, 0),
    ],
    ids=["no key", "Q", "A", "P", "O", "Q and P", "A and O", "Q and A", "O and P"],
)
@pytest.mark.parametrize("which", ["tip", "swivel"])
def test_a_key_held_turns_the_cube_by_hand_for_as_long_as_it_is_held(held, tip, swivel, which):
    frames_gone = 7
    assembly = built(f": main ( -- angle ) 100 hand.steer  {100 + frames_gone} hand.steer  hand.{which} ;")

    left = run_image(assembly.image, assembly.org, port_input=keyboard(held)).registers.hl

    way = {"tip": tip, "swivel": swivel}[which]
    since_the_first_look = model.steered(model.steered(0, 100, way), frames_gone, way)
    assert left == since_the_first_look, (
        f"with {held or 'no key'} held, hand.{which} should be {since_the_first_look}: "
        f"{model.HAND_PACE} of the 65536 in a turn for every frame gone, Q and P turning "
        f"one way and A and O the other; it is {left}"
    )


@pytest.mark.parametrize(
    "frame, tip, swivel",
    [(0, 0, 0), (400, 0, 0), (1542, 0, 0), (30000, 0, 0), (0, 16384, 0), (0, 0, 16384), (1542, 9000, 52000)],
)
def test_the_arms_turn_as_the_model_says(frame, tip, swivel):
    assembly = built(f": main ( -- ) {tip} {swivel} cube.lean  {frame} motion.angles cube.turn ;")
    run = run_image(assembly.image, assembly.org)
    table = assembly.symbols["data:cube.table"]

    def kept(arm: int, which: int) -> int:
        return model.signed(run.word(table + (arm * ARM_CELLS + which) * 2))

    arms = model.arms(*model.angles_at(frame), tip, swivel)
    turned = [(kept(arm, X_NOW), kept(arm, Y_NOW)) for arm in range(3)]
    facings = [kept(arm, FACING) for arm in range(3)]

    assert turned == [(x, y) for x, y, _ in arms], (
        f"at frame {frame}, tipped {tip} and swivelled {swivel} by hand, the arms should "
        "point where the model turns them: each from rest about x, then y, then z, then "
        "swivelled about y and tipped about x, and rounded to a pixel each time"
    )
    assert facings == [model.cross(arms[(arm + 1) % 3], arms[(arm + 2) % 3]) for arm in range(3)], (
        "the face at an arm's end should face the eye by what the other two arms span on the screen"
    )


def test_the_model_shows_a_square_face_when_the_cube_is_at_rest():
    square = [row.strip() for row in model.picture_turned(0, 0, 0) if row.strip()]

    assert square == ["=" * 12] * 12, (
        "a cube at rest should show the face turned toward the eye, 96 pixels "
        "each way, as twelve rows of twelve of its character"
    )


@pytest.mark.parametrize(
    "tip, swivel, face",
    [(model.QUARTER, 0, "%"), (0, model.QUARTER, "."), (-model.QUARTER, 0, "|"), (0, -model.QUARTER, "@")],
    ids=["Q brings up the face below", "P brings round the face on the left", "A", "O"],
)
def test_the_model_turns_a_face_to_the_front_in_a_quarter_turn_by_hand(tip, swivel, face):
    square = [row.strip() for row in model.picture_turned(0, 0, 0, model.cell(tip), model.cell(swivel)) if row.strip()]

    assert square == [face * 12] * 12, (
        f"a cube at rest, tipped {tip} and swivelled {swivel} of the 65536 in a turn, "
        f"should show the face of {face} square on: Q tips the front of the cube up and "
        "A down, P swivels it to the right and O to the left"
    )


@BUILT_IN_FULL
def test_the_cube_is_drawn_as_the_model_draws_it():
    screen = shown_after(showing(FRAMES_APART, LEANT))

    assert screen == model.screen(model.picture(*LEANT), stand_in_font()), (
        "after pictures of the cube turned many ways, each drawn over the last, "
        "and one with it turned by hand as well, the screen should hold, byte "
        "for byte, the picture the model draws of the last, with its six faces "
        "and the depth of each"
    )


@BUILT_IN_FULL
def test_the_cube_left_to_turn_always_shows_rows_of_pictures_the_model_draws():
    assembly = compile_source(SOURCE.read_text(), path=SOURCE)
    run = run_for(under_the_font(assembly), FONT_AT, FRAMES_WATCHED * FRAME, entry=assembly.org)
    drawn = [model.picture(frame) for frame in range(FRAMES_WATCHED + 1)]
    rows = characters_on(run)

    strangers = [
        row for row, content in enumerate(rows) if all(picture[row] != content for picture in drawn)
    ]
    assert not strangers, (
        f"two seconds after it starts, every row of the screen should be that row of "
        f"the cube as the model draws it for one of the {FRAMES_WATCHED} frames so far, "
        f"since a picture is drawn row by row over the last; rows {strangers} are not"
    )
    assert FACE_CHARACTERS & set("".join(rows)), "and the cube should be on the screen"
