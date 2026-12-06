"""A word's static slots ride the stack round a call only when that call
can lead back into the word while it is still running."""

from dataclasses import replace

import pytest

from zf80.instructions import Instruction
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.placement import placed
from zf80.regcode import register_code

SPILLING = "4 times rot next"
LEAF = ": leaf ( n -- n ) 1+ ; noinline "
BUSY_CALLING = ": busy ( a b c -- r ) " + SPILLING + " {callee} + + ; noinline "
RECURSIVE = ": f ( a b c -- r ) a 1 < if b c + exit then a 1- b c {callee} a + b + c {last} ; "

CALLS_A_LEAF = LEAF + BUSY_CALLING.format(callee="leaf") + ": main 1000 2000 3000 busy ;"
CALLS_ITSELF = RECURSIVE.format(callee="f", last="+") + ": main 3 10 20 f ;"
CALLS_ITS_CALLER = (
    RECURSIVE.format(callee="g", last="+")
    + ": g ( a b c -- r ) a 1- c b f a + ; : main 3 10 20 f ;"
)
VECTOR_LEADS_BACK = (
    "vector back ( a b c -- r ) "
    + RECURSIVE.format(callee="back", last="+")
    + ": main f is back 3 10 20 f ;"
)
VECTOR_LEADS_AWAY = (
    "vector tick ( n -- n ) "
    + LEAF
    + BUSY_CALLING.format(callee="tick")
    + ": main leaf is tick 1000 2000 3000 busy ;"
)
VECTOR_LEADS_BACK_THROUGH_A_WORD = (
    "vector tick ( n -- n ) "
    ": round ( n -- n ) dup 9 < if exit then drop 1 2 3 busy ; noinline "
    + BUSY_CALLING.format(callee="tick")
    + ": main round is tick 1000 2000 3000 busy ;"
)
MULTIPLIES_AND_CALLS_ITSELF = RECURSIVE.format(callee="f", last="*") + ": main 3 10 20 f ;"

EXCHANGES_FOR_A_SLOT = 2


def words_of(source):
    return optimize(lower(parse(source))).functions


def exchanges_with_the_stack(source, word):
    code = register_code(placed(words_of(source)[word], is_entry=False))
    return sum(
        isinstance(item, Instruction) and item.opcode.mnemonic == "EX (SP),HL" for item in code
    )


def slots_of(source, word):
    return placed(words_of(source)[word], is_entry=False).spill_slots


@pytest.mark.parametrize(
    ("source", "word"),
    [
        pytest.param(CALLS_A_LEAF, "busy", id="callee-calls-nothing"),
        pytest.param(VECTOR_LEADS_AWAY, "busy", id="vector-to-a-word-that-calls-nothing"),
    ],
)
def test_slots_stay_in_memory_round_a_call_that_cannot_come_back(source, word):
    assert slots_of(source, word), f"'{word}' should keep values in static slots for this test to mean anything"
    assert exchanges_with_the_stack(source, word) == 0, (
        f"'{word}' should leave its slots where they are round a call that cannot lead back to it"
    )


@pytest.mark.parametrize(
    ("source", "word", "calls_that_come_back"),
    [
        pytest.param(CALLS_ITSELF, "f", 1, id="calls-itself"),
        pytest.param(CALLS_ITS_CALLER, "f", 1, id="calls-a-word-that-calls-it"),
        pytest.param(VECTOR_LEADS_BACK, "f", 1, id="vector-set-to-the-word"),
        pytest.param(
            VECTOR_LEADS_BACK_THROUGH_A_WORD, "busy", 1, id="vector-to-a-word-that-calls-it"
        ),
        pytest.param(
            MULTIPLIES_AND_CALLS_ITSELF, "f", 1, id="runtime-routine-beside-a-call-to-itself"
        ),
    ],
)
def test_slots_ride_the_stack_round_each_call_that_can_come_back(
    source, word, calls_that_come_back
):
    slots = len(slots_of(source, word))

    assert slots, f"'{word}' should keep values in static slots for this test to mean anything"
    assert exchanges_with_the_stack(source, word) == (
        EXCHANGES_FOR_A_SLOT * slots * calls_that_come_back
    ), (
        f"'{word}' should move each slot to the stack and back round every call that can "
        "lead back to it, and round no other"
    )


@pytest.mark.parametrize(
    ("source", "word", "through"),
    [
        pytest.param(CALLS_A_LEAF, "busy", set(), id="callee-calls-nothing"),
        pytest.param(CALLS_A_LEAF, "leaf", set(), id="word-that-calls-nothing"),
        pytest.param(CALLS_ITSELF, "f", {"f"}, id="calls-itself"),
        pytest.param(CALLS_ITS_CALLER, "f", {"g"}, id="calls-a-word-that-calls-it"),
        pytest.param(CALLS_ITS_CALLER, "g", {"f"}, id="called-by-the-word-it-calls"),
        pytest.param(VECTOR_LEADS_BACK, "f", {"back"}, id="vector-set-to-the-word"),
        pytest.param(VECTOR_LEADS_AWAY, "busy", set(), id="vector-to-a-word-that-calls-nothing"),
        pytest.param(
            VECTOR_LEADS_BACK_THROUGH_A_WORD, "busy", {"tick"}, id="vector-to-a-word-that-calls-it"
        ),
        pytest.param(
            VECTOR_LEADS_BACK_THROUGH_A_WORD, "round", {"busy"}, id="word-a-vector-leads-to"
        ),
        pytest.param(
            MULTIPLIES_AND_CALLS_ITSELF, "f", {"f"}, id="runtime-routine-beside-a-call-to-itself"
        ),
    ],
)
def test_optimizer_names_the_callees_a_word_can_be_entered_again_through(source, word, through):
    assert words_of(source)[word].reentered_through == through, (
        f"'{word}' should be marked as open to being entered again through exactly "
        "the callees that can reach it"
    )


def test_word_of_unknown_callers_saves_its_slots_round_every_word_it_calls():
    busy = replace(words_of(CALLS_A_LEAF)["busy"], reentered_through=None)
    allocation = placed(busy, is_entry=False)
    exchanges = sum(
        isinstance(item, Instruction) and item.opcode.mnemonic == "EX (SP),HL"
        for item in register_code(allocation)
    )

    assert exchanges == EXCHANGES_FOR_A_SLOT * len(allocation.spill_slots), (
        "without the call graph every call to a word has to count as one that can come back"
    )
