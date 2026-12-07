import pytest

from zf80.banking import STACK_MARGIN, STACK_ROOM, stack_room
from zf80.compiler import compile_source
from zf80.instructions import WINDOW, Label, instruction
from zf80.labels import INTERRUPT_HANDLER
from zf80.machines import SPECTRUM_128K
from zf80.stack import stack_need


def item(line):
    if isinstance(line, tuple):
        return instruction(*line)
    return Label(line[:-1]) if line.endswith(":") else instruction(line)


def need(lines):
    return stack_need([item(line) for line in lines])


def call(label):
    return ("CALL nn", label)


START = ["start:", call("word:main"), "DI", "HALT"]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(["word:main:", "RET"], 2, id="one-call"),
        pytest.param(["word:main:", "PUSH HL", "POP HL", "RET"], 4, id="a-pair-pushed"),
        pytest.param(
            ["word:main:", "PUSH HL", call("word:a"), "POP HL", "RET", "word:a:", "PUSH BC", "POP BC", "RET"],
            8,
            id="a-call-with-a-pair-pushed-round-it",
        ),
        pytest.param(
            ["word:main:", call("word:a"), call("word:b"), "RET", "word:a:", "RET",
             "word:b:", "PUSH HL", "PUSH DE", "POP DE", "POP HL", "RET"],
            8,
            id="the-deeper-of-two-calls",
        ),
        pytest.param(
            ["word:main:", "OR A", ("JP Z,nn", "shallow"), "PUSH HL", "PUSH DE", "POP DE", "POP HL",
             "shallow:", "RET"],
            6,
            id="the-deeper-arm-of-a-branch",
        ),
        pytest.param(
            ["word:main:", ("JP nn", "word:a"), "word:a:", "PUSH HL", "POP HL", "RET"],
            4,
            id="a-jump-to-a-word-adds-no-return-address",
        ),
        pytest.param(
            ["word:main:", "back:", "PUSH HL", "POP HL", "DEC B", ("JP NZ,nn", "back"), "RET"],
            4,
            id="a-loop-that-pops-what-it-pushes",
        ),
        pytest.param(
            ["word:main:", "PUSH HL", "EX (SP),HL", "POP HL", "RET"],
            4,
            id="an-exchange-with-the-stack-moves-nothing",
        ),
    ],
)
def test_the_stack_goes_as_deep_as_the_deepest_way_through_the_calls(lines, expected):
    assert need([*START, *lines]) == expected, (
        f"the stack should be taken to need {expected} bytes"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:main:", call("word:main"), "RET"], id="a-word-that-calls-itself"),
        pytest.param(
            ["word:main:", call("word:a"), "RET", "word:a:", call("word:main"), "RET"],
            id="two-words-that-call-each-other",
        ),
        pytest.param(
            ["word:main:", "back:", "PUSH HL", "DEC B", ("JP NZ,nn", "back"), "RET"],
            id="a-loop-that-pushes-on-every-pass",
        ),
    ],
)
def test_a_stack_with_no_bound_is_not_given_one(lines):
    assert need([*START, *lines]) is None, "no number should be given where the depth has no bound"


def test_an_interrupt_adds_its_return_address_and_what_the_handler_pushes():
    handler = [f"{INTERRUPT_HANDLER}:", "PUSH HL", "POP HL", "EI", "RET"]

    assert need([*START, "word:main:", "RET", *handler]) == 2 + 4, (
        "an interrupt can come at the deepest point, so its two bytes and "
        "the handler's own are added"
    )


def test_a_call_through_a_vector_may_reach_any_word_whose_address_is_taken():
    lines = [
        *START,
        "word:main:", ("LD HL,nn", "word:deep"), ("LD (nn),HL", "vector:v"), call("word:v"), "RET",
        "word:deep:", "PUSH HL", "PUSH DE", "POP DE", "POP HL", "RET",
        "word:v:",
    ]
    items = [item(line) for line in lines]
    items += [Label("vector:v", ahead=1), instruction("JP nn", "unset"), Label("unset"), instruction("RET")]

    assert stack_need(items) == 2 + 2 + 4, (
        "the call of the vector should count for the deepest word IS can point it at"
    )


@pytest.mark.parametrize(
    ("need", "expected"),
    [
        pytest.param(None, STACK_ROOM, id="no-bound-known"),
        pytest.param(10, 10 + STACK_MARGIN, id="a-shallow-program"),
        pytest.param(700, 700 + STACK_MARGIN, id="a-deep-program"),
    ],
)
def test_the_room_left_to_the_stack_is_what_it_needs_and_a_margin(need, expected):
    assert stack_room(need) == expected, (
        "the stack should be left what the call graph says it needs, or the "
        "old 256 bytes where that is not known"
    )


NESTED = (
    ": inner ( n -- m ) 3 * 1+ ; noinline "
    ": middle ( n -- m ) inner inner 7 + inner ; noinline "
    ": main ( -- n ) 5 middle 2 times middle next ;"
)


def test_a_compiled_program_says_how_deep_its_stack_goes():
    assembly = compile_source(NESTED, machine=SPECTRUM_128K)

    assert assembly.stack_need == 8, (
        "start calls the entry, which calls main, which calls middle, which "
        "calls inner: four return addresses and nothing pushed"
    )


BODY = "3 * 7 + dup 5 * xor " * 6
COLD_AND_HOT = (
    "variable seed "
    f": setup ( n -- m ) {BODY} ; "
    f": step ( n -- m ) {BODY} 1+ ; "
    ": main seed @ setup 100 times step next ;"
)


@pytest.mark.parametrize(("past", "moved"), [(0, ()), (1, ("setup",))])
def test_resident_memory_may_end_where_the_stack_s_room_begins(past, moved):
    whole = compile_source(COLD_AND_HOT, machine=SPECTRUM_128K)
    org = WINDOW - stack_room(whole.stack_need) - len(whole.image) + past
    assembly = compile_source(COLD_AND_HOT, org=org, machine=SPECTRUM_128K)

    assert (whole.stack_need < STACK_ROOM, assembly.moved) == (True, moved), (
        "a program should stay whole while it ends below the room its own "
        "stack needs, and have a word moved once it is a byte longer"
    )
