from itertools import product

import pytest

from zf80 import runtime
from zf80.harness import run_image
from zf80.instructions import assemble, instruction
from zf80.labels import word_label

ORG = 0x8000
CELL = 0x10000
SMALL = (1, 2, 7, 100, 128)
BYTES = (0, 1, 2, 7, 99, 128, 129, 200, 255)
CELLS = (*BYTES, 256, 1000, 9801, 12345, 0x7FFF, 0x8000, 0x8001, 0xFFFF)
SAMPLES = {runtime.SMALL_MAX: SMALL, runtime.BYTE_MAX: BYTES, runtime.CELL_MAX: CELLS}


def quotient_and_remainder(dividend, divisor):
    return dividend // divisor, dividend % divisor


EXPECTED = {
    runtime.MULTIPLY: lambda a, b: (a * b % CELL,),
    runtime.MULTIPLY_BYTES: lambda a, b: (a * b,),
    runtime.MULTIPLY_TO_DOUBLE: lambda a, b: (a * b % CELL, a * b // CELL),
    runtime.DIVIDE: quotient_and_remainder,
    runtime.DIVIDE_BY_BYTE: quotient_and_remainder,
    runtime.DIVIDE_BY_SMALL: quotient_and_remainder,
    runtime.DIVIDE_BYTES: quotient_and_remainder,
    runtime.DIVIDE_BYTE_BY_SMALL: quotient_and_remainder,
}
DIVISIONS = {name for name, model in EXPECTED.items() if model is quotient_and_remainder}


def calls(name):
    routine = runtime.ROUTINES[name]
    return [
        pytest.param(name, left, right, id=f"{name.split(' ', 1)[1]}-{left}-{right}")
        for left, right in product(*(SAMPLES[limit] for limit in routine.limits))
        if right or name not in DIVISIONS
    ]


def returned(name, left, right):
    caller = [
        instruction("LD HL,nn", left),
        instruction("LD DE,nn", right),
        instruction("CALL nn", word_label(name)),
        instruction("RET"),
    ]
    registers = run_image(assemble([*caller, *runtime.ROUTINES[name].items], ORG).image, ORG).registers
    return registers.hl, registers.de


@pytest.mark.parametrize(
    ("name", "left", "right"),
    [call for name in EXPECTED for call in calls(name)],
)
def test_routine_returns_its_results_in_hl_then_de(name, left, right):
    expected = EXPECTED[name](left, right)

    assert returned(name, left, right)[: len(expected)] == expected, (
        f"{name} of {left} and {right} should return {expected} in HL then DE"
    )


def test_every_routine_has_an_expected_result():
    assert set(runtime.ROUTINES) == set(EXPECTED), (
        "every runtime routine should be checked against a model of what it computes"
    )


@pytest.mark.parametrize("name", sorted(runtime.ROUTINES))
def test_routine_starts_at_the_label_calls_use(name):
    first = runtime.ROUTINES[name].items[0]

    assert getattr(first, "name", None) == word_label(name), (
        "a routine should begin with the label a call to it jumps to"
    )


@pytest.mark.parametrize("name", sorted(runtime.ROUTINES))
def test_routine_names_cannot_be_written_as_words(name):
    assert " " in name, (
        "a routine's name should contain a space, so that no word in a program "
        "can have the same name"
    )


@pytest.mark.parametrize(
    ("name", "left", "right", "most_ticks"),
    [
        pytest.param(runtime.MULTIPLY_BYTES, 255, 255, 300, id="multiply-bytes"),
        pytest.param(runtime.DIVIDE_BYTE_BY_SMALL, 255, 1, 350, id="divide-byte-by-small"),
        pytest.param(runtime.DIVIDE_BY_SMALL, 0xFFFF, 1, 640, id="divide-by-small"),
    ],
)
def test_routines_the_kernels_lean_on_stay_fast(name, left, right, most_ticks):
    caller = [
        instruction("LD HL,nn", left),
        instruction("LD DE,nn", right),
        instruction("CALL nn", word_label(name)),
        instruction("RET"),
    ]
    with_call = run_image(assemble([*caller, *runtime.ROUTINES[name].items], ORG).image, ORG).ticks
    without = run_image(assemble([*caller[:2], caller[3]], ORG).image, ORG).ticks

    assert with_call - without <= most_ticks, (
        f"a call to {name} should take at most {most_ticks} T-states, its return included"
    )
