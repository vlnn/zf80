from itertools import product

import pytest

from runtime_models import DIVISIONS, EXPECTED

from zf80 import runtime
from zf80.harness import run_image
from zf80.instructions import assemble, instruction
from zf80.labels import word_label

ORG = 0x8000
SMALL = (1, 2, 7, 100, 128)
BYTES = (0, 1, 2, 7, 99, 128, 129, 200, 255)
CELLS = (*BYTES, 256, 1000, 9801, 12345, 0x7FFF, 0x8000, 0x8001, 0xFFFF)
SAMPLES = {runtime.SMALL_MAX: SMALL, runtime.BYTE_MAX: BYTES, runtime.CELL_MAX: CELLS}


def calls(name):
    routine = runtime.ROUTINES[name]
    return [
        pytest.param(name, left, right, id=f"{name.split(' ', 1)[1]}-{left}-{right}")
        for left, right in product(*(SAMPLES[limit] for limit in routine.limits))
        if right or name not in DIVISIONS
    ]


TABLES = [
    pytest.param(runtime.ROUTINES, id="fast"),
    pytest.param(runtime.COMPACT, id="compact"),
]


def returned(table, name, left, right):
    caller = [
        instruction("LD HL,nn", left),
        instruction("LD DE,nn", right),
        instruction("CALL nn", word_label(name)),
        instruction("RET"),
    ]
    registers = run_image(assemble([*caller, *table[name].items], ORG).image, ORG).registers
    return registers.hl, registers.de


def size_of(routine):
    return len(assemble(routine.items, ORG).image)


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(
    ("name", "left", "right"),
    [call for name in EXPECTED for call in calls(name)],
)
def test_routine_returns_its_results_in_hl_then_de(table, name, left, right):
    expected = EXPECTED[name](left, right)

    assert returned(table, name, left, right)[: len(expected)] == expected, (
        f"{name} of {left} and {right} should return {expected} in HL then DE"
    )


@pytest.mark.parametrize("name", sorted(runtime.ROUTINES))
def test_compact_routine_keeps_the_name_results_and_limits_of_the_fast_one(name):
    fast, compact = runtime.ROUTINES[name], runtime.COMPACT[name]

    assert (compact.name, compact.returns, compact.limits) == (
        fast.name,
        fast.returns,
        fast.limits,
    ), "a compact routine should be callable exactly where the fast one is"


@pytest.mark.parametrize(
    "name",
    [
        runtime.MULTIPLY,
        runtime.MULTIPLY_BYTES,
        runtime.MULTIPLY_BY_BYTE_TO_DOUBLE,
        runtime.DIVIDE_BY_BYTE,
        runtime.DIVIDE_BY_SMALL,
        runtime.DIVIDE_BYTES,
        runtime.DIVIDE_BYTE_BY_SMALL,
    ],
)
def test_compact_routine_is_less_than_half_the_size_of_the_spelled_out_one(name):
    assert size_of(runtime.COMPACT[name]) * 2 < size_of(runtime.ROUTINES[name]), (
        f"the compact {name} should loop over its bits and take under half the bytes"
    )


def test_every_routine_that_computes_has_an_expected_result():
    computing = {name for name, routine in runtime.ROUTINES.items() if not routine.acts}

    assert computing == set(EXPECTED), (
        "every runtime routine that only computes should be checked against "
        "a model of what it computes"
    )


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(
    ("value", "port", "written"),
    [
        pytest.param(5, 0x00FE, (0x00FE, 5), id="border"),
        pytest.param(0x1234, 0x7FFD, (0x7FFD, 0x34), id="low-byte-to-a-sixteen-bit-port"),
        pytest.param(0, 0xBFFD, (0xBFFD, 0), id="zero"),
    ],
)
def test_port_out_routine_writes_the_low_byte_of_hl_to_the_port_in_bc(table, value, port, written):
    caller = [
        instruction("LD HL,nn", value),
        instruction("LD BC,nn", port),
        instruction("CALL nn", word_label(runtime.PORT_OUT)),
        instruction("RET"),
    ]
    run = run_image(assemble([*caller, *table[runtime.PORT_OUT].items], ORG).image, ORG)

    assert [(w.port, w.value) for w in run.port_writes] == [written], (
        "the routine should make one write, with the whole port number on the bus"
    )


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("port", [0xFEFE, 0x7FFE, 0x00FE])
def test_port_in_routine_returns_the_answer_of_the_port_in_bc_as_a_byte(table, port):
    caller = [
        instruction("LD BC,nn", port),
        instruction("CALL nn", word_label(runtime.PORT_IN)),
        instruction("RET"),
    ]
    image = assemble([*caller, *table[runtime.PORT_IN].items], ORG).image
    asked = []

    def answer(port):
        asked.append(port)
        return port >> 8

    run = run_image(image, ORG, port_input=answer)

    assert (asked, run.registers.hl) == ([port], port >> 8), (
        "the routine should ask the port once, with all sixteen bits, and "
        "return its answer with a zero high byte"
    )


def test_routines_that_touch_the_machine_are_marked_as_acting():
    acting = {name for name, routine in runtime.ROUTINES.items() if routine.acts}

    assert acting == {runtime.PORT_OUT, runtime.PORT_IN, runtime.SYNC, runtime.FRAMES}, (
        "port access, waiting for a frame and reading the frame counter do "
        "something besides computing, so a call to one must never be "
        "dropped or worked out when compiling"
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
        pytest.param(
            runtime.MULTIPLY_BY_BYTE_TO_DOUBLE, 0xFFFF, 255, 400, id="multiply-by-byte-to-double"
        ),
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
