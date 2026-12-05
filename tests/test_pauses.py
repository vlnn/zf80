import pytest

from zf80.harness import run_image
from zf80.instructions import assemble, instruction
from zf80.pauses import IMPOSSIBLE, delay

ORG = 0x8000
SMALL = [n for n in range(1, 400) if n not in IMPOSSIBLE]
LARGE = [1000, 3633, 3634, 3650, 3700, 8512, 69_888, 70_908, 300_001, 1_000_000, 2_000_003]
SET_UP = [
    instruction("LD HL,nn", 0x1234),
    instruction("LD DE,nn", 0x5678),
    instruction("LD BC,nn", 0x9ABC),
    instruction("LD A,n", 0x42),
    instruction("OR A"),
]


def ran(*items):
    image = assemble([*SET_UP, *items, instruction("RET")], ORG).image
    return run_image(image, ORG, tick_budget=10_000_000)


@pytest.mark.parametrize("ticks", [*SMALL, *LARGE])
def test_delay_takes_exactly_the_t_states_asked_for(ticks):
    assert ran(*delay(ticks)).ticks - ran().ticks == ticks, (
        f"the code for a pause of {ticks} should take {ticks} T-states in the emulator"
    )


@pytest.mark.parametrize("ticks", [4, 8, 10, 21, 25, 29, 76, 77, 100, 3633, 3634, 8512, 300_001])
def test_delay_leaves_every_register_and_the_flags_as_they_were(ticks):
    before, after = ran().registers, ran(*delay(ticks)).registers

    assert (after.af, after.bc, after.de, after.hl) == (before.af, before.bc, before.de, before.hl), (
        "a pause should change nothing but the time"
    )


@pytest.mark.parametrize("ticks", sorted(IMPOSSIBLE))
def test_delay_has_no_code_for_the_few_counts_no_instructions_add_up_to(ticks):
    assert delay(ticks) is None, (
        f"no instructions that change nothing take exactly {ticks} T-states"
    )


def test_the_counts_without_code_are_the_small_odd_ones_and_two_even_ones():
    assert IMPOSSIBLE == {1, 2, 3, 5, 6, 7, 9, 11, 13, 15, 17, 19, 23, 27}, (
        "everything from 28 T-states on should be possible, and every even "
        "count from 8"
    )


def test_delay_of_nothing_is_no_code():
    assert delay(0) == (), "a pause of no T-states should be no instructions"


@pytest.mark.parametrize(("ticks", "most_bytes"), [(100, 16), (8512, 30), (69_888, 40), (1_000_000, 60)])
def test_long_delay_is_a_loop_and_not_a_row_of_nops(ticks, most_bytes):
    assert len(assemble(delay(ticks), ORG).image) <= most_bytes, (
        "a long pause should count round a loop"
    )
