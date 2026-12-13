"""The cube of examples/retrocube, against a model of it in Python that
takes none of its short cuts. examples/retrocube/README.md says what each
short cut is."""

import os
from math import pi, sin
from pathlib import Path

import pytest

import retrocube_model as model
from zf80.compiler import compile_source
from zf80.harness import Run, run_for, run_image
from zf80.instructions import Assembly
from zf80.machines import SPECTRUM_48K

SOURCE = Path(__file__).parent.parent / "examples" / "retrocube" / "retrocube.zf"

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
FRAMES_WATCHED = 100
FACE_CHARACTERS = {character for _, _, character in model.FACES}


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
    return f"include motion.zf\ninclude cube.zf\ninclude picture.zf\n{main}"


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


def showing(frames: tuple[int, ...]) -> str:
    """A main that shows the cube as it is at each of the frames. The word
    that shows one is kept a call: written out for every frame, it makes a
    main that the compiler takes many minutes over."""
    shows = "  ".join(f"{frame} shown-at" for frame in frames)
    return (
        ": shown-at ( frame -- ) motion.angles cube.turn picture.show ; noinline\n"
        f": main ( -- ) picture.init  {shows} ;"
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


@pytest.mark.parametrize("frame", [0, 400, 1542, 30000])
def test_the_arms_turn_as_the_model_says(frame):
    assembly = built(f": main ( -- ) {frame} motion.angles cube.turn ;")
    run = run_image(assembly.image, assembly.org)
    table = assembly.symbols["data:cube.table"]

    def kept(arm: int, which: int) -> int:
        return model.signed(run.word(table + (arm * ARM_CELLS + which) * 2))

    arms = model.arms(*model.angles_at(frame))
    turned = [(kept(arm, X_NOW), kept(arm, Y_NOW)) for arm in range(3)]
    facings = [kept(arm, FACING) for arm in range(3)]

    assert turned == [(x, y) for x, y, _ in arms], (
        f"at frame {frame} the arms should point where the model turns them, "
        "each turned from rest about x, then y, then z and rounded to a pixel each time"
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


@BUILT_IN_FULL
def test_the_cube_is_drawn_as_the_model_draws_it():
    screen = shown_after(showing(FRAMES_APART))

    assert screen == model.screen(model.picture(FRAMES_APART[-1]), stand_in_font()), (
        "after pictures of the cube turned many ways, each drawn over the last, "
        "the screen should hold, byte for byte, the picture the model draws of "
        "the last, with its six faces and the depth of each"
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
