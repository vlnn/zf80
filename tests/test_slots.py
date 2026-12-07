from pathlib import Path

import pytest

from zf80.effects import ALL
from zf80.instructions import Label, instruction
from zf80.labels import is_spill_slot, result_slot, spill_slot, timing_label, value_slot
from zf80.ir import Value
from zf80.compiler import compile_source
from zf80.peephole import tidy
from zf80.slots import in_operands

KERNELS = Path(__file__).parent.parent / "kernels"
SLOT = spill_slot("w", Value(7))
OTHER = spill_slot("w", Value(9))
RESULT = result_slot("w", 0)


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


def store(pair, slot=SLOT):
    return (f"LD (nn),{pair}", slot)


def load(pair, slot=SLOT):
    return (f"LD {pair},(nn)", slot)


CALL = ("CALL nn", "word:other")


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        pytest.param(SLOT, True, id="spill-slot"),
        pytest.param(RESULT, False, id="result-slot"),
        pytest.param(value_slot("w", Value(7)), False, id="value-slot"),
        pytest.param("data:buffer", False, id="data"),
        pytest.param(None, False, id="no-operand"),
        pytest.param(5, False, id="number"),
    ],
)
def test_only_a_spill_slot_is_private_to_its_word(label, expected):
    assert is_spill_slot(label) == expected, (
        "is_spill_slot should hold for the slots of spilled values and nothing else"
    )


def test_a_slot_is_not_loaded_into_the_pair_that_holds_it_on_every_path():
    lines = [
        "word:", store("HL"), "OR A", ("JP Z,nn", "over"), "INC DE", "over:", load("HL"), CALL,
        load("HL"), "RET",
    ]

    assert tidied(lines) == [
        "word:", store("HL"), "OR A", ("JP Z,nn", "over"), "INC DE", "over:", CALL,
        load("HL"), "RET",
    ], "a load should go where every way to it leaves the slot's value in the pair"


def test_a_slot_another_pair_holds_on_every_path_is_copied_from_it():
    lines = [
        "word:", store("DE"), "OR A", ("JP Z,nn", "over"), "INC BC", "over:", load("HL"), CALL,
        load("DE"), "RET",
    ]

    assert tidied(lines)[5:8] == ["over:", "LD H,D", "LD L,E"], (
        "a pair should be copied from the one that holds the slot's value "
        "instead of being loaded from memory"
    )


def test_a_load_moves_to_the_one_path_that_lost_the_value():
    lines = [
        "word:", store("HL"), "OR A", ("JP Z,nn", "over"), CALL, "over:", load("HL"), CALL,
        load("HL"), "RET",
    ]

    assert tidied(lines) == [
        "word:", store("HL"), "OR A", ("JP Z,nn", "over"), CALL, load("HL"), "over:", CALL,
        load("HL"), "RET",
    ], "the load should run only after the call that changed HL"


def test_a_load_moves_to_before_the_jump_that_arrives_without_the_value():
    lines = [
        "word:", store("HL"), "OR A", ("JP Z,nn", "over"), CALL, ("JP nn", "join"),
        "over:", "INC DE", "join:", load("HL"), CALL, load("HL"), "RET",
    ]

    assert tidied(lines)[4:7] == [CALL, load("HL"), ("JP nn", "join")], (
        "the load should be placed before the jump on the path that lost the value"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            [
                "word:", store("HL"), "INC HL", "OR A", ("JP Z,nn", "over"), store("HL"),
                "over:", load("HL"), CALL, load("HL"), "RET",
            ],
            id="lost-on-a-conditional-jump",
        ),
        pytest.param(
            [
                "word:", store("HL"), "OR A", ("JP Z,nn", "over"), CALL,
                "over:", "INC HL", load("HL"), CALL, load("HL"), "RET",
            ],
            id="pair-used-before-the-load",
        ),
        pytest.param(
            [
                "word:", "OR A", ("JP Z,nn", "over"), CALL,
                "over:", load("HL"), CALL, load("HL"), "RET",
            ],
            id="value-on-no-path",
        ),
        pytest.param(
            [
                "word:", store("HL"), "OR A", ("JP Z,nn", timing_label(0)), CALL,
                f"{timing_label(0)}:", load("HL"), CALL, load("HL"), "RET",
            ],
            id="label-that-times-a-pause",
        ),
    ],
)
def test_a_load_stays_where_moving_it_would_change_what_runs(lines):
    assert tidied(lines) == lines, "the load should stay where it is"


def test_a_store_of_what_the_slot_already_holds_goes():
    lines = ["word:", load("DE"), "INC HL", store("DE"), CALL, load("DE"), "RET"]

    assert tidied(lines) == ["word:", load("DE"), "INC HL", CALL, load("DE"), "RET"], (
        "storing a pair back to the slot it was loaded from should be dropped"
    )


def test_a_store_moves_to_the_one_path_that_changed_the_value():
    lines = [
        "word:", "OR A", ("JP Z,nn", "else"), "INC DE", ("JP nn", "join"),
        "else:", load("DE"), "INC HL", "join:", store("DE"), CALL, load("DE"), "RET",
    ]

    assert tidied(lines) == [
        "word:", "OR A", ("JP Z,nn", "else"), "INC DE", store("DE"), ("JP nn", "join"),
        "else:", load("DE"), "INC HL", "join:", CALL, load("DE"), "RET",
    ], "the store should run only on the path that made a new value"


def test_a_store_nothing_loads_again_goes():
    lines = ["word:", "INC HL", store("HL"), "RET"]

    assert tidied(lines) == ["word:", "INC HL", "RET"], (
        "a store to a spill slot that is not loaded before the word ends should be dropped"
    )


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(["word:", "INC HL", ("LD (nn),HL", RESULT), "RET"], id="result-slot"),
        pytest.param(
            ["word:", store("HL"), CALL, load("HL"), "RET"],
            id="loaded-after-a-call",
        ),
    ],
)
def test_a_store_that_may_be_read_stays(lines):
    assert tidied(lines) == lines, "the store should stay"


def test_a_store_sinks_to_the_branch_that_loads_the_slot():
    lines = [
        "word:", "INC HL", store("HL"), "LD A,(HL)", "OR A", ("JP Z,nn", "skip"),
        CALL, load("HL"), "skip:", "RET",
    ]

    assert tidied(lines) == [
        "word:", "INC HL", "LD A,(HL)", "OR A", ("JP Z,nn", "skip"),
        store("HL"), CALL, load("HL"), "skip:", "RET",
    ], "the store should run only when the call that needs it does"


def test_a_store_sinks_past_the_label_of_a_block_reached_no_other_way():
    lines = [
        "word:", "INC HL", store("HL"), "OR A", ("JP Z,nn", "skip"),
        "arm:", CALL, load("HL"), "skip:", "RET",
    ]

    assert tidied(lines)[3:7] == [("JP Z,nn", "skip"), "arm:", store("HL"), CALL], (
        "the store should go under the label of the branch, where its weight is the branch's"
    )


def test_a_store_sinks_to_a_jump_target_reached_no_other_way():
    lines = [
        "word:", "INC HL", store("HL"), "OR A", ("JP NZ,nn", "arm"), "RET",
        "arm:", CALL, load("HL"), "RET",
    ]

    assert tidied(lines) == [
        "word:", "INC HL", "OR A", ("JP NZ,nn", "arm"), "RET",
        "arm:", store("HL"), CALL, load("HL"), "RET",
    ], "the store should move to the block the jump leads to"


def test_a_value_stays_in_its_pair_round_a_loop_and_goes_to_memory_only_for_the_arm():
    lines = [
        "word:",
        "body:", "INC HL", store("HL"), "LD A,(HL)", "OR A", ("JP Z,nn", "else"),
        "arm:", CALL,
        "else:", "join:", load("HL"), "DEC B", ("JP NZ,nn", "body"), "RET",
    ]

    assert tidied(lines) == [
        "word:",
        "body:", "INC HL", "LD A,(HL)", "OR A", ("JP Z,nn", "else"),
        "arm:", store("HL"), CALL, load("HL"),
        "else:", "join:", "DEC B", ("JP NZ,nn", "body"), "RET",
    ], (
        "the pass that skips the arm should neither store nor load, and the "
        "arm should store before its call and load after it"
    )


def test_a_slot_loaded_into_a_pair_nothing_reads_is_not_loaded():
    lines = ["word:", store("HL"), CALL, load("DE"), ("LD DE,nn", 5), load("HL"), "RET"]

    assert tidied(lines, returned="DEHL") == [
        "word:", store("HL"), CALL, ("LD DE,nn", 5), load("HL"), "RET",
    ], "a load into DE should be dropped when DE is overwritten before it is read"


def test_a_store_made_on_every_pass_of_a_loop_is_made_once_before_it():
    lines = [
        "word:", "back:", store("HL"), CALL, load("HL"), "OR A", ("JP NZ,nn", "back"), "RET",
    ]

    assert tidied(lines) == [
        "word:", store("HL"), "back:", CALL, load("HL"), "OR A", ("JP NZ,nn", "back"), "RET",
    ], "the way back arrives with HL just loaded from the slot, so only the way in stores"


def test_a_slot_is_the_operand_of_the_load_that_runs_most():
    code = [
        item(text)
        for text in ["word:", store("DE"), CALL, load("HL"), "hot:", CALL, load("DE"), "RET"]
    ]

    inside = in_operands(code, [1, 1, 1, 1, 8, 8, 8, 8])

    assert inside[6:8] == [Label(SLOT, ahead=1), instruction("LD DE,nn", 0)], (
        "the load that runs eight times should become a load of a constant "
        "whose two bytes the slot's label names"
    )
    assert inside[:6] == code[:6], "the store and the other load should still name the slot"


def test_a_slot_no_load_is_left_of_keeps_no_label_in_the_code():
    code = [item(text) for text in ["word:", store("DE", OTHER), "RET"]]

    assert in_operands(code, [1, 1, 1]) == code, (
        "a slot that is only stored should be left to the memory after the word"
    )


def test_a_compiled_word_keeps_a_spilled_value_inside_an_instruction():
    assembly = compile_source((KERNELS / "k_sieve.zf").read_text())
    slots = [address for name, address in assembly.symbols.items() if is_spill_slot(name)]

    assert slots and all(address < assembly.symbols["data:flags"] for address in slots), (
        "every spill slot k_sieve loads should lie inside its code, as the "
        "operand of a load, and none in the memory after it"
    )
