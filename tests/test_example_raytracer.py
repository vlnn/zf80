"""The raytracer of examples/raytracer, against a model of it in Python
that takes none of its short cuts. examples/raytracer/README.md says what
each short cut is and what the figures here are."""

import os
from math import isqrt
from pathlib import Path

import pytest

import raytracer_model as model
from zf80.compiler import compile_source
from zf80.harness import run_image

SOURCE = Path(__file__).parent.parent / "examples" / "raytracer" / "raytracer.zf"
PICTURE = SOURCE.with_suffix(".png")
README = SOURCE.with_name("README.md")

BUILT_IN_FULL = pytest.mark.skipif(
    not os.environ.get("ZF80_EXAMPLES"),
    reason="set ZF80_EXAMPLES=1 to build the raytracer, which takes minutes",
)

CELL = 0x10000
SCREEN = slice(0x4000, 0x5B00)
TICK_BUDGET = 200_000_000

MIDDLE_COLUMN, MIDDLE_LINE, DEPTH = 128, 96, 256

RAYS_THE_README_COUNTS = "3 723"
PIXELS_THE_README_COUNTS = "147"


def arithmetic_with(main: str) -> str:
    """The example's arithmetic and its ray, with a main of the test's own."""
    return f"include whole.zf\ninclude ray.zf\n{main}"


def left_by(main: str) -> int:
    assembly = compile_source(arithmetic_with(main), path=SOURCE)
    return run_image(assembly.image, assembly.org).registers.hl


def slant(col: int, line: int) -> int:
    dx, dy = col - MIDDLE_COLUMN, MIDDLE_LINE - line
    return (dx * dx + dy * dy) // DEPTH + DEPTH


@pytest.mark.parametrize(
    "a, b",
    [(0, 0), (1, 1), (-30, 127), (45, -127), (-38, 95), (255, 127), (255, -95), (255, 255), (255, 354)],
)
def test_a_product_comes_out_of_the_quarter_squares(a, b):
    left = left_by(f": main ( -- n ) whole.tabulate  {a} {b} *small ;")

    assert left == a * b % CELL, (
        f"{a} {b} *small should leave their product, {a * b % CELL}, from the "
        f"table of quarter squares; it left {left}"
    )


@pytest.mark.parametrize("n", [0, 1, -1, 95, -127, 200, -276, 319])
def test_a_square_comes_out_of_the_quarter_squares(n):
    left = left_by(f": main ( -- n ) whole.tabulate  {n} ² ;")

    assert left == n * n % CELL, (
        f"{n} ² should leave its square, {n * n % CELL}, from the table of "
        f"quarter squares; it left {left}"
    )


@pytest.mark.parametrize("n", [0, 1, 2, 3, 4, 15, 16, 17, 255, 256, 1599, 1600, 1601, 32767, 32768, 65535])
def test_a_square_root_is_the_whole_number_whose_square_is_not_over(n):
    left = left_by(f": main ( -- root ) {n} √ ;")

    assert left == isqrt(n), (
        f"{n} √ should leave {isqrt(n)}, the largest whole number whose square "
        f"is not over {n}; it left {left}"
    )


@pytest.mark.parametrize(
    "col, line, n",
    [
        (128, 96, 200),
        (129, 95, 255),
        (1, 1, 1),
        (1, 1, 255),
        (255, 191, 246),
        (255, 1, 128),
        (37, 143, 211),
        (201, 55, 77),
    ],
)
def test_dividing_by_the_slant_through_its_reciprocal_is_exact(col, line, n):
    left = left_by(
        f": main ( -- q ) whole.tabulate ray.tabulate  {col} {line} ray.aim  {n} ray.÷slant ;"
    )

    assert left == n * DEPTH // slant(col, line), (
        f"{n} depths divided by the slant of the ray through ({col}, {line}), "
        f"{slant(col, line)}, should be {n * DEPTH // slant(col, line)}; the "
        f"reciprocal and its correction gave {left}"
    )


def test_the_picture_in_the_readme_is_the_one_the_model_draws():
    assert model.png_rows(PICTURE.read_bytes()) == model.png_rows(model.png()), (
        "raytracer.png should hold the picture the model draws, each pixel "
        f"{model.PICTURE_SCALE} across and down"
    )


@pytest.mark.parametrize(
    "figure, counted, of_what",
    [
        (RAYS_THE_README_COUNTS, lambda: model.grid(in_spans=True)[1], "rays cast when bands are traced in spans"),
        (
            PIXELS_THE_README_COUNTS,
            lambda: model.pixels_apart(model.screen(in_spans=True), model.screen(in_spans=False)),
            "pixels that differ from the picture with a ray for every block",
        ),
    ],
    ids=["rays", "pixels"],
)
def test_the_readme_gives_the_figures_the_model_counts(figure, counted, of_what):
    assert f"{counted():,}".replace(",", " ") == figure, (
        f"the model should count {figure} {of_what}, as the README says"
    )
    assert figure in README.read_text(), f"the README should give the {figure} {of_what}"


@BUILT_IN_FULL
def test_the_raytracer_draws_the_picture_the_model_draws():
    assembly = compile_source(SOURCE.read_text(), path=SOURCE)
    run = run_image(assembly.image, assembly.org, tick_budget=TICK_BUDGET)

    assert run.memory[SCREEN] == model.screen(), (
        "the screen should hold, byte for byte, the picture the model draws "
        "with its plain products and divisions"
    )
