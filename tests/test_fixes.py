"""Traps that used to pass in silence."""

import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import LEVELS
from zf80.machines import SPECTRUM_48K, SPECTRUM_128K


def message_of(source, machine=SPECTRUM_48K):
    with pytest.raises(CompileError) as raised:
        compile_source(source, machine=machine)
    return raised.value.message


@pytest.mark.parametrize(
    ("source", "name"),
    [
        pytest.param(": dup ( n -- m ) 1+ ; : main 5 dup ;", "dup", id="a-word-called-dup"),
        pytest.param("variable swap : main 5 swap ! ;", "swap", id="a-variable-called-swap"),
        pytest.param("create + 1 c, : main 1 ;", "+", id="data-called-plus"),
        pytest.param("vector @ ( a -- n ) : main 1 ;", "@", id="a-vector-called-fetch"),
        pytest.param(": c! ( b a -- ) 2drop ; : main 1 ;", "c!", id="a-word-called-c-store"),
        pytest.param(": i ( -- n ) 3 ; : main i ;", "i", id="a-word-called-i"),
        pytest.param(": exit ( -- ) ; : main 1 ;", "exit", id="a-word-called-exit"),
        pytest.param(": u/mod ( a b -- r q ) ; : main 1 ;", "u/mod", id="a-word-called-u-slash-mod"),
        pytest.param("7 constant rol8 : main 1 ;", "rol8", id="a-constant-called-rol8"),
    ],
)
def test_a_core_word_cannot_be_defined_again(source, name):
    assert message_of(source) == f"'{name}' is a core word and cannot be defined again", (
        "defining a name the compiler already gives a meaning should be an "
        "error, not a definition that is quietly never used"
    )


@pytest.mark.parametrize(
    ("machine", "source", "message"),
    [
        pytest.param(
            SPECTRUM_48K,
            ": main 300 lines pause ;",
            "300 LINES is 67200 T-states, more than the 65535 a cell holds",
            id="48k",
        ),
        pytest.param(
            SPECTRUM_128K,
            ": main 288 lines ;",
            "288 LINES is 65664 T-states, more than the 65535 a cell holds",
            id="128k",
        ),
        pytest.param(
            SPECTRUM_48K,
            "300 constant tall : main tall lines ;",
            "300 LINES is 67200 T-states, more than the 65535 a cell holds",
            id="through-a-constant",
        ),
    ],
)
def test_lines_that_do_not_fit_a_cell_are_an_error(machine, source, message):
    assert message_of(source, machine) == message, (
        "LINES of a known count should not wrap round in silence"
    )


def test_the_most_lines_a_cell_holds_still_compile():
    assembly = compile_source(": main ( -- t ) 292 lines ;")

    assert run_image(assembly.image, assembly.org).word(assembly.symbols["slot:main.r0"]) == 65_408, (
        "292 lines of 224 T-states are 65408 and fit"
    )


LOOP_WITH_PAUSE = ": main 8 times i $fe p! 200 pause next ;"


@pytest.mark.parametrize("level", sorted(LEVELS))
def test_every_pass_of_a_loop_round_a_pause_takes_the_same_time(level):
    assembly = compile_source(LOOP_WITH_PAUSE, level=LEVELS[level])
    times = [w.tick for w in run_image(assembly.image, assembly.org).port_writes]
    gaps = {later - earlier for earlier, later in zip(times, times[1:])}

    assert (len(times), len(gaps)) == (8, 1), (
        "a loop with a pause in it is timed by hand, so it should be neither "
        "written out nor doubled: all seven gaps between its writes equal"
    )


def test_a_loop_without_a_pause_is_still_written_out_at_the_fast_level():
    source = "create b 8 allot : main 0 b 8 walk c@ + next ;"
    sizes = [len(compile_source(source, level=LEVELS[level]).image) for level in ("s", "3")]

    assert sizes[1] > sizes[0], "the rule about pauses should not stop other loops being written out"


@pytest.mark.parametrize(
    ("level", "between"),
    [pytest.param("2", 19, id="default"), pytest.param("3", 19, id="fast")],
)
def test_port_write_takes_its_value_straight_into_a(level, between):
    assembly = compile_source(": main 1 $fe p! 2 $fe p! ;", level=LEVELS[level])
    first, second = run_image(assembly.image, assembly.org).port_writes

    assert second.tick - first.tick == between, (
        "from one write to the next of the same port: LD A,value and "
        "OUT (C),A, with the port still in BC and nothing loaded through HL"
    )


@pytest.mark.parametrize("level", ["2", "3"])
def test_port_write_to_another_port_loads_bc_again(level):
    assembly = compile_source(": main 1 $fe p! 2 $7ffd p! ;", level=LEVELS[level])
    first, second = run_image(assembly.image, assembly.org).port_writes

    assert (second.port, second.tick - first.tick) == (0x7FFD, 29), (
        "from a write to one port to a write to another: LD BC,port, "
        "LD A,value and OUT (C),A"
    )
