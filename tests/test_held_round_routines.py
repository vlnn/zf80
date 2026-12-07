import pytest

from zf80.compiler import compile_source
from zf80.harness import run_image
from zf80.instructions import Instruction
from zf80.levels import LEVELS
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.placement import placed
from zf80.regcode import register_code
from zf80.tuning import tuned

BORDER = 0xFE
ALL_LEVELS = sorted(LEVELS)


def stack_uses(source, level):
    """How many pushes the code of `main` makes."""
    module = tuned(optimize(lower(parse(source)), LEVELS[level]), LEVELS[level])
    code = register_code(placed(module.functions["main"], True, LEVELS[level]), LEVELS[level])
    return sum(
        isinstance(item, Instruction) and item.opcode.mnemonic.startswith("PUSH") for item in code
    )


@pytest.mark.parametrize(
    ("source", "levels", "pushes"),
    [
        pytest.param(": main ( -- ) 10 times i $fe p! next ;", ALL_LEVELS, 0, id="a-counter-round-a-port-write"),
        pytest.param(
            ": main ( -- ) 10 times 7 $fe p! next ;", ALL_LEVELS, 0, id="a-counter-the-write-does-not-use"
        ),
        pytest.param(
            ": main ( -- n ) 10 times $fe p@ drop next 3 ;", ALL_LEVELS, 0, id="a-counter-round-a-port-read"
        ),
        pytest.param(
            ": main ( -- n ) 0 10 times $fe p@ + next ;",
            ["s"],
            1,
            id="a-counter-and-a-total-round-a-port-read-that-leaves-one-pair-free",
        ),
        pytest.param(
            ": main ( -- n ) 0 10 times frames + next ;",
            ALL_LEVELS,
            0,
            id="a-counter-and-a-total-round-the-frame-count",
        ),
        pytest.param(
            "variable v : main ( -- n ) 0 10 times v c@ i 1+ * + next ;",
            ["2"],
            1,
            id="a-counter-and-a-total-round-a-multiplication-that-changes-its-argument",
        ),
    ],
)
def test_a_value_is_saved_only_from_a_routine_that_changes_its_register(source, levels, pushes):
    assert [stack_uses(source, level) for level in levels] == [pushes] * len(levels), (
        "a routine that leaves a pair alone should need nothing pushed for a value held there"
    )


def ran(source, level, port_input=lambda port: 0xFF):
    assembly = compile_source(source, level=LEVELS[level])
    run = run_image(assembly.image, assembly.org, port_input=port_input)
    slots = sorted(name for name in assembly.symbols if name.startswith("slot:main.r"))
    writes = [(write.port, write.value) for write in run.port_writes]
    return writes, [run.word(assembly.symbols[slot]) for slot in slots]


def port_number_low(port):
    return port & 0xFF


@pytest.mark.parametrize("level", ALL_LEVELS)
@pytest.mark.parametrize(
    ("source", "writes", "results"),
    [
        pytest.param(
            ": main ( -- a b c ) 11 22 33 5 $fe p! ;",
            [(BORDER, 5)],
            [11, 22, 33],
            id="three-values-round-a-write",
        ),
        pytest.param(
            ": w ( a b c -- d ) a $fe p! b $fe p! c $fe p! a b + c + ; noinline : main ( -- d ) 1 2 3 w ;",
            [(BORDER, 1), (BORDER, 2), (BORDER, 3)],
            [6],
            id="values-written-and-still-wanted",
        ),
        pytest.param(
            ": w ( port value -- sum ) value port p! port value + ; noinline : main ( -- sum ) $12fe 7 w ;",
            [(0x12FE, 7)],
            [0x1305],
            id="the-port-and-the-value-wanted-after-the-write",
        ),
        pytest.param(
            ": main ( -- n ) 0 6 times i $fe p! i + next ;",
            [(BORDER, n) for n in reversed(range(6))],
            [15],
            id="a-counter-and-a-total-round-a-write",
        ),
        pytest.param(
            ": main ( -- n m ) 0 0 5 times $34fe p@ + swap i + swap next ;",
            [],
            [10, 5 * 0xFE],
            id="two-totals-and-a-counter-round-a-read",
        ),
        pytest.param(
            ": w ( port -- sum ) port p@ port + ; noinline : main ( -- sum ) $12fe w ;",
            [],
            [0x12FE + 0xFE],
            id="the-port-wanted-after-the-read",
        ),
        pytest.param(
            ": w ( a b c -- d ) a $fe p@ + b + $fd p@ + c + ; noinline : main ( -- d ) 100 200 300 w ;",
            [],
            [600 + 0xFE + 0xFD],
            id="three-values-round-two-reads",
        ),
        pytest.param(
            ": main ( -- n ) 0 9 times frames + i + next ;",
            [],
            [36],
            id="a-counter-and-a-total-round-the-frame-count",
        ),
        pytest.param(
            "variable v : main ( -- n ) 9 v c! 0 10 times v c@ i 1+ * + next ;",
            [],
            [9 * 55],
            id="a-counter-and-a-total-round-a-multiplication-of-bytes",
        ),
        pytest.param(
            "variable v : main ( -- n ) 200 v c! 0 12 times v c@ i 1+ / + next ;",
            [],
            [sum(200 // n for n in range(1, 13))],
            id="a-counter-and-a-total-round-a-division-of-bytes",
        ),
        pytest.param(
            "variable v : w ( a b c -- d ) v c@ a 255 and * b + c + ; noinline "
            ": main ( -- d ) 6 v c! 7 1000 2000 w ;",
            [],
            [3042],
            id="two-inputs-round-a-multiplication",
        ),
    ],
)
def test_values_held_round_a_routine_come_through_it(source, writes, results, level):
    assert ran(source, level, port_number_low) == (writes, results), (
        "what is held in registers round a port access, the frame count or arithmetic "
        "should be what it was afterwards"
    )
