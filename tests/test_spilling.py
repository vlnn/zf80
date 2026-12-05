from pathlib import Path

import pytest
from programs import PROGRAMS

from zf80.ir import Pop, Push
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse
from zf80.placement import placed
from zf80.regalloc import _Attempt, allocate

KERNELS = Path(__file__).parent.parent / "kernels"
SOURCES = [pytest.param(p.values[0], id=p.id) for p in PROGRAMS]


def allocations_of(source):
    module = optimize(lower(parse(source)))
    return {
        name: allocate(function, is_entry=name == "main")
        for name, function in module.functions.items()
    }


@pytest.mark.parametrize("source", SOURCES)
def test_every_word_is_allocated_registers(source):
    assert None not in allocations_of(source).values(), (
        "no word should need the slot-only code generator now that values can spill"
    )


@pytest.mark.parametrize(
    ("source", "spills"),
    [
        pytest.param(": main 1 2 3 times swap next ;", False, id="three-live-pairs"),
        pytest.param(": main 1000 2000 3000 4 times rot next ;", True, id="three-cells-and-a-counter"),
        pytest.param(
            ": main 1 2 3 4 5 6 9 times swap rot next ;",
            False,
            id="slots-a-loop-leaves-alone-take-no-pair",
        ),
    ],
)
def test_values_spill_only_when_the_pairs_run_out(source, spills):
    assert bool(allocations_of(source)["main"].spill_slots) == spills, (
        "static slots should be used exactly when three pairs are not enough"
    )


def test_the_recursive_kernel_parks_two_values_on_the_stack():
    fib = allocations_of((KERNELS / "k_fib.zf").read_text())["fib"]
    stack_traffic = [
        type(item)
        for block in fib.function.blocks
        for item in block.instructions
        if isinstance(item, Push | Pop)
    ]

    assert (stack_traffic, fib.saved and any(fib.saved.values()), fib.spill_slots) == (
        [Push, Pop, Push, Pop],
        False,
        (),
    ), (
        "fib should push its argument and its first result across the two calls, "
        "with nothing saved around a call and no static slot"
    )


KERNEL_FILES = sorted((Path(__file__).parent.parent / "kernels").glob("*.zf"))


@pytest.mark.parametrize("kernel", KERNEL_FILES, ids=lambda path: path.stem)
def test_no_value_stays_in_memory_that_would_fit_a_register(kernel):
    module = optimize(lower(parse(kernel.read_text())))
    needless = []
    for name, function in module.functions.items():
        allocation = allocate(function, is_entry=name == "main")
        attempt = _Attempt(function, is_entry=name == "main")
        spilled = [slot.rsplit(".s", 1)[1] for slot in allocation.spill_slots]
        victims = [v for v in attempt.run((), may_spill=True)[1] if str(v.id) in spilled]
        for victim in victims:
            fewer = tuple(v for v in victims if v != victim)
            if attempt.run(fewer, may_spill=False)[0] is not None:
                needless.append((name, victim))

    assert needless == [], (
        "allocate should bring back to a register every value that fits once "
        "the others are placed"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "create t 40 allot : main t 8 times i over !  i over 2 + !  5 + next drop ;",
            id="two-cells-stored-through-one-pointer",
        ),
        pytest.param(
            "create t 40 allot : main t 8 times dup @ 1+ over ! 2 + next drop ;",
            id="one-cell-fetched-and-stored-through-one-pointer",
        ),
    ],
)
def test_pointer_used_for_several_cells_stays_in_a_register(source):
    main = optimize(lower(parse(source))).functions["main"]

    assert placed(main).spill_slots == (), (
        "a pointer should not be tied to HL for its whole life because cells are "
        "read or written through it; each access can borrow HL"
    )
