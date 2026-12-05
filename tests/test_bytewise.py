import pytest

from plain_loops import ONE_BODY_PER_TEST

from zf80.bench import kernel_cost
from zf80.ir import Load8
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.regalloc import allocate

BUFFER = "create buf 256 allot "


def allocation_of(source):
    return allocate(optimize(lower(parse(source))).functions["main"])


def loads_of(allocation):
    return [
        item
        for block in allocation.function.blocks
        for item in block.instructions
        if isinstance(item, Load8)
    ]


@pytest.mark.parametrize(
    ("source", "kept_in_a"),
    [
        pytest.param(
            BUFFER + ": main 0 buf 9 walk c@ + next ;",
            True,
            id="added-at-once",
        ),
        pytest.param(
            BUFFER + ": main 0 buf 9 walk c@ xor rol8 next ;",
            True,
            id="start-of-a-byte-chain",
        ),
    ],
)
def test_a_fetched_byte_skips_the_register_pairs_when_used_at_once(source, kept_in_a):
    allocation = allocation_of(source)
    (load,) = loads_of(allocation)

    assert (load.result in allocation.facts.in_a) == kept_in_a, (
        "a byte read once by the next instruction should stay in A"
    )


@pytest.mark.parametrize(
    ("body", "prefix", "ticks_per_iteration"),
    [
        pytest.param("over swap c! 1+", "0", 33, id="fill-with-a-returned-count"),
        pytest.param("c@ +", "0", 47, id="sum-bytes-into-a-cell"),
        pytest.param("c@ xor rol8", "0", 39, id="xor-and-rotate"),
        pytest.param(
            "over swap c!  dup 2* 2* + 3 + 255 and",
            "1",
            54,
            id="times-five-plus-three",
        ),
    ],
)
def test_byte_loops_cost_what_the_selected_instructions_cost(
    body, prefix, ticks_per_iteration
):
    def cost(length):
        source = BUFFER + f": main {prefix} buf {length} walk {body} next ;"
        return kernel_cost(source, ONE_BODY_PER_TEST).ticks

    assert (cost(200) - cost(100)) / 100 == ticks_per_iteration, (
        "a loop over bytes should stay within the registers and A"
    )
