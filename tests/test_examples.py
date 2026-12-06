import os
import re
from pathlib import Path

import pytest

from zf80.compiler import compile_source
from zf80.harness import Run, run_image
from zf80.lower import lower
from zf80.machines import SPECTRUM_48K, SPECTRUM_128K, Machine
from zf80.parser import parse

EXAMPLES = Path(__file__).parent.parent / "examples"
SOURCES = sorted(path for path in EXAMPLES.glob("*/*.zf") if path.stem == path.parent.name)
TETRIS = EXAMPLES / "tetris" / "tetris.zf"
WRITTEN_FOR = {"plasma-128k": SPECTRUM_128K}

PLAYED_IN_FULL = pytest.mark.skipif(
    not os.environ.get("ZF80_EXAMPLES"),
    reason="set ZF80_EXAMPLES=1 to build and play the examples, which takes minutes",
)

CONSTANT = r"^\S+ constant {name}$"
PAUSE = re.compile(r"^: pause .*; noinline$", re.MULTILINE)
FRAME = 69_888
TICK_TOLERANCE = FRAME // 10

WIDTH = 10
PIECE_LETTERS = ".IOTSZJL"
PIECE_BITS = 7
SCORE_UNIT = 10_000
TICK_BUDGET = 1_000_000_000

# What tetris.c's own test machine prints after its demonstration game.
REFERENCE_PIECES = 60
REFERENCE_LINES = 21
REFERENCE_SCORE = 1400
REFERENCE_BOARD = [
    *[".........."] * 15,
    "..I.......",
    "..I...OO..",
    "..IJJJOOLL",
    "JTIS.LSSOO",
    "IZTTTOOSS.",
]


def constant_line(source: str, name: str) -> str:
    lines = re.findall(CONSTANT.format(name=re.escape(name)), source, re.MULTILINE)
    assert len(lines) == 1, f"the example should define the constant {name} exactly once"
    return lines[0]


def with_constant(source: str, name: str, value: int) -> str:
    return source.replace(constant_line(source, name), f"{value} constant {name}")


def pause_alone(source: str) -> str:
    """A program that is one tick of the example's delay and nothing else."""
    return "\n".join(
        [
            constant_line(source, "tick-passes"),
            constant_line(source, "any-port"),
            PAUSE.search(source).group(),
            ": main ( -- ) pause ;",
        ]
    )


def bounded_game(source: str) -> str:
    """The same program with no delay, ending after the reference's game."""
    return with_constant(with_constant(source, "tick-passes", 1), "test-pieces", REFERENCE_PIECES)


def board_rows(run: Run, board: int) -> list[str]:
    cells = run.memory[board : board + WIDTH * len(REFERENCE_BOARD)]
    letters = "".join(PIECE_LETTERS[cell & PIECE_BITS] for cell in cells)
    return [letters[start : start + WIDTH] for start in range(0, len(letters), WIDTH)]


def machine_of(path: Path) -> Machine:
    return WRITTEN_FOR.get(path.stem, SPECTRUM_48K)


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.stem)
def test_examples_are_in_the_language_the_compiler_accepts(path):
    module = lower(parse(path.read_text(), path), machine_of(path))

    assert "main" in module.functions, (
        f"{path.name} should parse and resolve every word it uses, down to its "
        f"main, on the {machine_of(path).name} it is written for"
    )


def test_tetris_tick_lasts_a_frame_of_the_spectrum():
    assembly = compile_source(pause_alone(TETRIS.read_text()))
    ticks = run_image(assembly.image, assembly.org).ticks

    assert abs(ticks - FRAME) <= TICK_TOLERANCE, (
        f"a tick of the game's delay should take a fiftieth of a second, {FRAME} "
        f"T-states give or take a tenth, as the compiler builds it now; it takes "
        f"{ticks}, so tick-passes in tetris.zf needs measuring again"
    )


@PLAYED_IN_FULL
def test_tetris_plays_the_demonstration_game_of_the_c_original():
    assembly = compile_source(bounded_game(TETRIS.read_text()))
    run = run_image(assembly.image, assembly.org, tick_budget=TICK_BUDGET)

    def variable(name: str) -> int:
        return run.word(assembly.symbols[f"data:{name}"])

    score = variable("score-high") * SCORE_UNIT + variable("score-low")
    played = (variable("pieces"), variable("lines"), score)

    assert played == (REFERENCE_PIECES, REFERENCE_LINES, REFERENCE_SCORE), (
        "the machine's game should take the pieces, clear the lines and score "
        "the points that tetris.c's test machine reports"
    )
    assert board_rows(run, assembly.symbols["data:board"]) == REFERENCE_BOARD, (
        "the board should end as tetris.c's test machine prints it"
    )
