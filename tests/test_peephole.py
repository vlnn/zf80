import pytest

from zf80.effects import ALL
from zf80.instructions import Label, instruction
from zf80.labels import timing_label
from zf80.peephole import tidy


def item(line):
    if isinstance(line, tuple):
        return instruction(*line)
    return Label(line[:-1]) if line.endswith(":") else instruction(line)


def line(item):
    if isinstance(item, Label):
        return f"{item.name}:"
    if item.operand is None:
        return item.opcode.mnemonic
    return (item.opcode.mnemonic, item.operand)


def tidied(lines, returned=ALL):
    return [line(i) for i in tidy([item(text) for text in lines], frozenset(returned))]


def without(lines, *dropped):
    return [text for index, text in enumerate(lines) if index not in dropped]


JUMPS_TO_WHAT_FOLLOWS = [
    pytest.param(["word:", ("JP nn", "next"), "next:", "RET"], id="plain-jump"),
    pytest.param(["word:", "OR A", ("JP Z,nn", "next"), "next:", "RET"], id="conditional-jump"),
    pytest.param(
        ["word:", ("JP nn", "next"), "other:", "next:", "RET"],
        id="only-labels-in-between",
    ),
]


@pytest.mark.parametrize("lines", JUMPS_TO_WHAT_FOLLOWS)
def test_tidy_drops_a_jump_to_the_instruction_that_follows_it(lines):
    jump = next(index for index, text in enumerate(lines) if isinstance(text, tuple))

    assert tidied(lines) == without(lines, jump), (
        "tidy should drop a jump whose target is the next instruction anyway"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", ("JP nn", "next"), "INC HL", "next:", "RET"],
            id="an-instruction-is-skipped",
        ),
        pytest.param(
            ["word:", "next:", "INC HL", ("JP nn", "next")],
            id="backward-jump",
        ),
        pytest.param(["word:", ("JP nn", "elsewhere"), "next:", "RET"], id="other-target"),
    ],
)
def test_tidy_keeps_a_jump_that_goes_somewhere_else(lines):
    assert tidied(lines) == lines, "tidy should keep a jump that skips or repeats code"


REPEATED_LOADS = [
    pytest.param(
        ["word:", "LD A,C", ("CP n", 1), "LD A,C", ("CP n", 2), "RET"],
        3,
        id="compare-keeps-a",
    ),
    pytest.param(
        ["word:", "LD C,A", "OR A", "LD A,C", "RET"],
        3,
        id="copy-out-of-a-then-back",
    ),
    pytest.param(
        ["word:", "LD A,C", "LD B,A", "INC HL", "LD A,B", "RET"],
        4,
        id="equal-through-a-third-register",
    ),
    pytest.param(
        ["word:", "LD A,C", "start:", ("CP n", 1), ("JP Z,nn", "out"), "LD A,C", ("CP n", 2), ("JP NZ,nn", "start"), "out:", "RET"],
        5,
        id="every-way-into-a-loop-agrees",
    ),
    pytest.param(
        ["word:", "LD A,C", ("CP n", 1), ("JP Z,nn", "join"), "INC HL", "join:", "LD A,C", "RET"],
        6,
        id="both-arms-of-a-branch-agree",
    ),
]


@pytest.mark.parametrize(("lines", "repeated"), REPEATED_LOADS)
def test_tidy_drops_a_load_of_what_a_register_already_holds(lines, repeated):
    assert tidied(lines) == without(lines, repeated), (
        "tidy should drop a register copy when both registers are known to be equal"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            ["word:", "LD A,C", ("SUB n", 1), "LD A,C", "RET"],
            id="a-was-changed",
        ),
        pytest.param(
            ["word:", "LD A,C", "OR A", "INC C", "LD A,C", "RET"],
            id="source-was-changed",
        ),
        pytest.param(
            ["word:", "LD A,C", "OR A", "INC BC", "LD A,C", "RET"],
            id="source-changed-as-half-of-a-pair",
        ),
        pytest.param(
            ["word:", "LD A,C", ("CALL nn", "word"), "LD A,C", "RET"],
            id="a-call-in-between",
        ),
        pytest.param(
            ["word:", "LD A,C", ("CP n", 1), ("JP Z,nn", "join"), ("SUB n", 1), "join:", "LD A,C", "RET"],
            id="one-arm-disagrees",
        ),
        pytest.param(
            ["word:", "LD A,C", "OR A", "start:", "LD A,C", "RLCA", ("JP NZ,nn", "start"), "RET"],
            id="the-way-back-into-a-loop-disagrees",
        ),
    ],
)
def test_tidy_keeps_a_load_whose_registers_may_differ(lines):
    assert tidied(lines) == lines, (
        "tidy should keep a register copy unless every path makes it redundant"
    )


DEAD_LOADS = [
    pytest.param(
        ["word:", "LD C,A", ("LD C,n", 1), "RET"],
        1,
        id="copy-overwritten-unread",
    ),
    pytest.param(
        ["word:", ("LD BC,nn", 0xFFFF), ("LD BC,nn", 7), "RET"],
        1,
        id="pair-constant-overwritten-unread",
    ),
    pytest.param(
        ["word:", ("LD E,n", 3), "OR A", ("JP Z,nn", "other"), ("LD E,n", 1), "RET", "other:", ("LD E,n", 2), "RET"],
        1,
        id="overwritten-on-every-path",
    ),
    pytest.param(
        ["word:", "start:", "LD A,(HL)", "LD C,A", "INC HL", "OR A", ("JP NZ,nn", "start"), ("LD C,n", 0), "RET"],
        3,
        id="unread-all-round-a-loop",
    ),
]


@pytest.mark.parametrize(("lines", "dead"), DEAD_LOADS)
def test_tidy_drops_a_load_nothing_reads(lines, dead):
    assert tidied(lines) == without(lines, dead), (
        "tidy should drop a load into a register that is overwritten before any read"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:", "LD C,A", "RET"], id="a-return-may-read-it"),
        pytest.param(
            ["word:", "LD C,A", ("CALL nn", "word"), ("LD C,n", 1), "RET"],
            id="a-call-may-read-it",
        ),
        pytest.param(
            ["word:", "LD C,A", ("JP nn", "elsewhere")],
            id="a-jump-out-of-the-word-may-lead-to-a-read",
        ),
        pytest.param(
            ["word:", ("LD BC,nn", 7), ("LD B,n", 1), "LD A,C", ("LD C,n", 2), "RET"],
            id="half-of-the-pair-is-read",
        ),
        pytest.param(
            ["word:", ("LD E,n", 3), "OR A", ("JP Z,nn", "other"), ("LD E,n", 1), "RET", "other:", "LD (HL),E", ("LD E,n", 2), "RET"],
            id="read-on-one-path",
        ),
        pytest.param(
            ["word:", "LD A,(HL)", ("LD A,n", 1), "RET"],
            id="reads-of-memory-are-left-alone",
        ),
    ],
)
def test_tidy_keeps_a_load_that_may_be_read(lines):
    assert tidied(lines) == lines, (
        "tidy should keep a load unless its register is dead on every path"
    )


@pytest.mark.parametrize(
    ("returned", "dropped"),
    [
        pytest.param("", (1, 2), id="nothing-returned-in-registers"),
        pytest.param("HL", (1,), id="only-hl-returned"),
        pytest.param("HLBC", (), id="hl-and-bc-returned"),
    ],
)
def test_tidy_keeps_at_a_return_only_the_registers_that_carry_results(returned, dropped):
    lines = ["word:", "LD C,A", ("LD HL,nn", 7), "RET"]

    assert tidied(lines, returned) == without(lines, *dropped), (
        "tidy should treat a register as read by RET only when a result returns in it"
    )


def test_tidy_leaves_a_byte_in_a_through_a_chain_of_comparisons():
    lines = [
        "word:",
        "LD A,(HL)",
        "LD C,A",
        "OR A",
        ("JP Z,nn", "done"),
        "first:",
        "LD A,C",
        ("CP n", 97),
        ("JP Z,nn", "count"),
        "LD A,C",
        ("CP n", 101),
        ("JP NZ,nn", "next"),
        "count:",
        "INC DE",
        ("JP nn", "next"),
        "skip:",
        "next:",
        "INC HL",
        "LD A,(HL)",
        "LD C,A",
        "OR A",
        ("JP NZ,nn", "first"),
        "done:",
        ("LD BC,nn", 0),
        "RET",
    ]

    assert tidied(lines) == without(lines, 2, 6, 9, 14, 19), (
        "tidy should keep the tested byte in A alone: no copy kept in C, no "
        "reload before each comparison, no jump to the next instruction"
    )


def test_a_jump_that_is_there_to_take_time_stays():
    onward = timing_label(0)
    items = [instruction("JP nn", onward), Label(onward), instruction("RET")]

    assert tidy(items, ()) == items, (
        "a jump to the next instruction inside a pause is ten T-states "
        "someone asked for"
    )
