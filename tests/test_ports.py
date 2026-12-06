from itertools import count

import pytest
from ir_interpreter import run_with_ports

from zf80.compiler import compile_source
from zf80.harness import PortWrite, run_image
from zf80.levels import LEVELS
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.tuning import tuned

BORDER = 0xFE


def high_byte_of_the_port(port):
    return port >> 8


def counting():
    """A port that answers 10, 11, 12, … whichever port is read."""
    answers = count(10)
    return lambda port: next(answers) & 0xFF


def compiled(source, port_input=high_byte_of_the_port, level="2"):
    assembly = compile_source(source, level=LEVELS[level])
    run = run_image(assembly.image, assembly.org, port_input=port_input)
    slots = sorted(name for name in assembly.symbols if name.startswith("slot:main.r"))
    return [(w.port, w.value) for w in run.port_writes], [run.word(assembly.symbols[s]) for s in slots]


WRITES = [
    pytest.param(": main 5 $fe p! ;", [(BORDER, 5)], id="a-value-to-a-port"),
    pytest.param(": main 1 $7ffd p! ;", [(0x7FFD, 1)], id="all-sixteen-bits-of-the-port"),
    pytest.param(": main $1234 $fe p! ;", [(BORDER, 0x34)], id="the-low-byte-of-the-value"),
    pytest.param(
        ": main 1 $fe p! 2 $fe p! 2 $fe p! ;",
        [(BORDER, 1), (BORDER, 2), (BORDER, 2)],
        id="every-write-in-order-also-the-same-twice",
    ),
    pytest.param(
        ": main 8 times i $fe p! next ;",
        [(BORDER, n) for n in reversed(range(8))],
        id="a-write-on-each-pass",
    ),
    pytest.param(
        ": main 200 times i $fe p! next ;",
        [(BORDER, n) for n in reversed(range(200))],
        id="a-write-on-each-of-many-passes",
    ),
    pytest.param(
        "create ports $fe , $bffd , : main 3 ports @ p! 4 ports 2 + @ p! ;",
        [(BORDER, 3), (0xBFFD, 4)],
        id="a-port-read-from-memory",
    ),
    pytest.param(
        ": border ( colour -- ) $fe p! ; : main 3 border 4 border ;",
        [(BORDER, 3), (BORDER, 4)],
        id="through-a-word",
    ),
    pytest.param(
        "create seen 0 , : main 7 $fe p! 1 seen ! 6 $fe p! seen @ $fe p! ;",
        [(BORDER, 7), (BORDER, 6), (BORDER, 1)],
        id="between-stores-to-memory",
    ),
]


@pytest.mark.parametrize("level", sorted(LEVELS))
@pytest.mark.parametrize(("source", "expected"), WRITES)
def test_port_store_writes_each_value_to_its_port_in_order(source, expected, level):
    writes, _ = compiled(source, level=level)

    assert writes == expected, (
        "P! should put the low byte of the value on the port, all sixteen "
        "bits of the port number on the bus, once for every P! that runs"
    )


READS = [
    pytest.param(": main $fefe p@ ;", high_byte_of_the_port, [0xFE], id="the-high-byte-reaches-the-bus"),
    pytest.param(": main $7ffe p@ $bffe p@ ;", high_byte_of_the_port, [0x7F, 0xBF], id="two-keyboard-rows"),
    pytest.param(": main $fe p@ $fe p@ + ;", counting, [21], id="the-same-port-is-read-again-each-time"),
    pytest.param(": main $fe p@ drop $fe p@ ;", counting, [11], id="a-read-is-made-even-if-dropped"),
    pytest.param(": main 0 4 times $fe p@ + next ;", counting, [10 + 11 + 12 + 13], id="a-read-on-each-pass"),
    pytest.param(
        "create ports $fbfe , : main ports @ p@ ;",
        high_byte_of_the_port,
        [0xFB],
        id="a-port-read-from-memory",
    ),
]


def fresh(port_input):
    return port_input() if port_input is counting else port_input


@pytest.mark.parametrize("level", sorted(LEVELS))
@pytest.mark.parametrize(("source", "port_input", "expected"), READS)
def test_port_fetch_reads_the_port_anew_every_time(source, port_input, expected, level):
    _, results = compiled(source, fresh(port_input), level)

    assert results == expected, (
        "P@ should leave what the port answers as a byte, asking again for "
        "every P@ that runs"
    )


def test_reads_and_writes_keep_their_order():
    source = ": main $fe p@ $fe p! $fe p@ $fe p! ;"
    writes, _ = compiled(source, counting())

    assert writes == [(BORDER, 10), (BORDER, 11)], (
        "each value read should be written before the next read is made"
    )


STAGES = {
    "lowered": lambda module: module,
    "optimized": optimize,
    "tuned": lambda module: tuned(optimize(module)),
}


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize(("source", "expected"), WRITES)
def test_no_pass_drops_merges_or_reorders_port_writes(source, expected, stage):
    module = STAGES[stage](lower(parse(source)))
    writes, _ = run_with_ports(module, high_byte_of_the_port)

    assert writes == expected, (
        "the intermediate form should make the same port writes after every pass"
    )


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize(("source", "port_input", "expected"), READS)
def test_no_pass_reuses_or_drops_a_port_read(source, port_input, expected, stage):
    module = STAGES[stage](lower(parse(source)))
    _, results = run_with_ports(module, fresh(port_input))

    assert list(results) == expected, (
        "the intermediate form should read the ports as often after every pass"
    )


def test_port_write_records_are_what_the_harness_reports():
    assembly = compile_source(": main 5 $fe p! ;")

    assert run_image(assembly.image, assembly.org).port_writes == (PortWrite(BORDER, 5),), (
        "the harness should report the write with its port and value"
    )


TWO_WRITES = ": main 1 $fe p! 2 $fe p! ;"
ROUTINE = "word:runtime port out"


@pytest.mark.parametrize(
    ("level", "has_routine"),
    [
        pytest.param("s", True, id="small-calls-the-routine"),
        pytest.param("2", False, id="default-writes-it-in-place"),
        pytest.param("3", False, id="fast-writes-it-in-place"),
    ],
)
def test_port_access_is_written_in_place_except_at_the_small_level(level, has_routine):
    assembly = compile_source(TWO_WRITES, level=LEVELS[level])

    assert (ROUTINE in assembly.symbols) == has_routine, (
        "the few instructions of a port write should stand where the write "
        "is made, saving the call and return, unless size is what counts"
    )


def test_port_write_in_place_saves_the_call_and_the_return():
    ticks = {}
    for level in ("s", "2"):
        assembly = compile_source(TWO_WRITES, level=LEVELS[level])
        first, second = run_image(assembly.image, assembly.org).port_writes
        ticks[level] = second.tick - first.tick

    assert ticks["s"] - ticks["2"] >= 17 + 10, (
        "between two writes, the code in place should be shorter by a CALL "
        "and a RET at the least"
    )
