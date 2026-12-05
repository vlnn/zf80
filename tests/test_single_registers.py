from pathlib import Path

import pytest

from zf80.ir import Store16
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.regalloc import PAIR_OF, allocate

KERNELS = Path(__file__).parent.parent / "kernels"


def registers_of(source):
    main = optimize(lower(parse(source))).functions["main"]
    return allocate(main).registers


def singles_in(registers):
    return {register for register in registers.values() if register in PAIR_OF}


def test_byte_values_in_the_crc_kernel_share_a_pair():
    singles = singles_in(registers_of((KERNELS / "k_crc.zf").read_text()))
    shared = [pair for pair in ("BC", "DE", "HL") if len({s for s in singles if PAIR_OF[s] == pair}) == 2]

    assert shared, (
        "two byte values should be able to live in the two halves of one pair"
    )


@pytest.mark.parametrize(
    ("source", "expects_singles"),
    [
        pytest.param(": main 0 200 times i 1+ + next ;", False, id="counter-added-as-a-cell"),
        pytest.param(": main 0 300 times 1+ next ;", False, id="counter-wider-than-a-byte"),
        pytest.param(
            "create b 9 allot : main 0 b 9 walk c@ xor rol8 next drop 7 ;",
            True,
            id="byte-accumulator-never-read-as-a-cell",
        ),
    ],
)
def test_single_registers_are_used_only_where_a_byte_suffices(source, expects_singles):
    assert bool(singles_in(registers_of(source))) == expects_singles, (
        "a value should take a single register only if every use reads one byte"
    )


BYTE_STORED_AS_A_CELL = "create t 40 allot : main t 8 times i 3 * over ! 5 + next drop ;"


def test_byte_stored_as_a_cell_takes_a_single_register():
    main = optimize(lower(parse(BYTE_STORED_AS_A_CELL))).functions["main"]
    allocation = allocate(main)
    stored = [
        allocation.registers[item.value]
        for block in allocation.function.blocks
        for item in block.instructions
        if isinstance(item, Store16)
    ]

    assert ([register in PAIR_OF for register in stored], allocation.spill_slots) == (
        [True],
        (),
    ), (
        "a value known to fit a byte should be stored as a cell from one register, "
        "its high byte written as zero, leaving a pair free for the pointer"
    )
