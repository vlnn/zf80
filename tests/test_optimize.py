import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80 import runtime
from zf80.addresses import Offset
from zf80.ir import Binary, BranchIfZero, Call, Const, Jump
from zf80.lower import lower
from zf80.optimize import optimize
from zf80.parser import parse


def lowered(source):
    return lower(parse(source))


def optimized_main(source):
    return optimize(lowered(source)).functions["main"]


def instructions_of(function):
    return [i for block in function.blocks for i in block.instructions]


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
def test_optimize_preserves_results(source, expected):
    module = lowered(source)

    assert run_function(optimize(module), "main") == run_function(module, "main"), (
        "optimised code should compute exactly what the unoptimised code does"
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(": main 5 1+ ;", id="prelude-call"),
        pytest.param(": add3 + + ; : main 1 2 3 add3 ;", id="user-call"),
        pytest.param(": a 1 ; : b a a + ; : main b b + ;", id="nested-calls"),
        pytest.param(
            ": bump ( n -- n ) 2 times 1+ next ; : main 5 bump bump ;",
            id="callee-with-a-loop",
        ),
    ],
)
def test_optimize_inlines_every_call(source):
    module = optimize(lowered(source))
    calls = [i for i in instructions_of(module.functions["main"]) if isinstance(i, Call)]

    assert (list(module.functions), calls) == (["main"], []), (
        "optimize should leave main alone in the module, with no calls in it"
    )


@pytest.mark.parametrize(
    ("source", "expected_constants"),
    [
        pytest.param(": main 2 3 + ;", [5], id="constant-addition"),
        pytest.param(": main 10 3 - ;", [7], id="constant-subtraction"),
        pytest.param(": main 1 2 - ;", [0xFFFF], id="folding-wraps"),
        pytest.param(": main 5 1+ 1+ 1- ;", [6], id="through-inlined-words"),
        pytest.param(
            ": twice ( n -- n ) dup + ; : main 3 twice twice ;",
            [12],
            id="through-inlined-user-words",
        ),
        pytest.param(": main #4000 u2/ u2/ ;", [0x1000], id="constant-halved"),
        pytest.param(": main #FFFF u2/ ;", [0x7FFF], id="halving-is-unsigned"),
        pytest.param(
            ": quarter ( n -- n ) u2/ u2/ ; : main #4000 quarter quarter ;",
            [0x0400],
            id="halved-through-inlined-user-words",
        ),
        pytest.param(": main 256 u2/ 28 - ;", [100], id="halved-then-added-to"),
        pytest.param(": main #81 rol8 ;", [0x03], id="constant-byte-rotated"),
        pytest.param(": main #1234 rol8 ;", [0x68], id="rotating-takes-the-low-byte"),
        pytest.param(": main 1 2 drop ;", [1], id="dropped-literal-is-removed"),
        pytest.param(": main 1 2 3 rot ;", [2, 3, 1], id="shuffles-cost-nothing"),
    ],
)
def test_optimize_folds_straight_line_code_to_constants(source, expected_constants):
    main = optimized_main(source)
    (block,) = main.blocks
    values = {i.result: i.value for i in block.instructions if isinstance(i, Const)}

    assert (
        [values[v] for v in block.terminator.values],
        len(block.instructions),
    ) == (expected_constants, len(set(expected_constants))), (
        "straight-line constant code should fold to one constant per distinct result"
    )


def test_optimize_cancels_the_index_adjustment_in_the_running_total():
    main = optimized_main(": main 0 200 times i 1+ + next ;")
    (header,) = [b for b in main.blocks if isinstance(b.terminator, BranchIfZero)]
    counter = header.params[0]
    binaries = [i for i in instructions_of(main) if isinstance(i, Binary)]
    additions = [i for i in binaries if i.op == "add"]

    assert (len(binaries), [counter in (a.left, a.right) for a in additions]) == (
        2,
        [True],
    ), (
        "I 1+ + should become one addition of the loop counter itself, "
        "leaving only that and the counter's decrement"
    )


@pytest.mark.parametrize(
    ("source", "expected_blocks"),
    [
        pytest.param(": main 5 1+ ;", 1, id="inlined-straight-line-call"),
        pytest.param(": main 0 3 times 1+ next ;", 4, id="loop-with-inlined-body"),
    ],
)
def test_optimize_merges_blocks_left_by_inlining(source, expected_blocks):
    assert len(optimized_main(source).blocks) == expected_blocks, (
        "blocks joined by a single unconditional jump should be merged"
    )



def test_optimize_drops_a_loop_value_that_only_feeds_itself():
    function = optimized_main(": main 7 0 100 times 1+ next drop ;")
    params = [param for block in function.blocks for param in block.params]

    assert len(params) == 1, (
        "optimize should keep the loop counter and drop the total nobody reads"
    )


FLAG_WORD_SOURCES = [
    pytest.param(
        "create b 1 allot "
        ": small? ( n -- flag ) dup 1 = if drop -1 exit then 2 = ; "
        ": main 0 b c@ small? if 1+ then ;",
        id="true-exit-then-comparison",
    ),
    pytest.param(
        "create b 1 allot "
        ": big? ( n -- flag ) dup 3 < if drop 0 exit then 7 < ; "
        ": main 0 b c@ big? if 1+ then ;",
        id="false-exit-then-comparison",
    ),
    pytest.param(
        "create b 1 allot "
        ": one-of? ( n -- flag ) dup 1 = if drop -1 exit then dup 2 = if drop -1 exit then 3 = ; "
        ": main 0 begin 1+ dup b c@ + one-of? until ;",
        id="flag-ends-a-loop",
    ),
]


def only_tests_its_own_parameter(block):
    return (
        not block.instructions
        and isinstance(block.terminator, BranchIfZero)
        and block.terminator.value in block.params
    )


def only_passes_control_on(block):
    return (
        not block.instructions
        and not block.params
        and isinstance(block.terminator, Jump)
        and not block.terminator.arguments
    )


@pytest.mark.parametrize("source", FLAG_WORD_SOURCES)
def test_optimize_tests_a_returned_flag_where_it_is_produced(source):
    blocks = optimized_main(source).blocks

    assert not list(filter(only_tests_its_own_parameter, blocks)), (
        "optimize should branch where each flag is produced, leaving no block "
        "that only tests a flag handed to it"
    )


@pytest.mark.parametrize("source", FLAG_WORD_SOURCES)
def test_optimize_keeps_no_flag_constant_that_only_chose_a_branch(source):
    constants = [i.value for i in instructions_of(optimized_main(source)) if isinstance(i, Const)]

    assert 0xFFFF not in constants, (
        "a true flag that only chooses a branch should become a jump, not a constant"
    )


@pytest.mark.parametrize("source", FLAG_WORD_SOURCES)
def test_optimize_sends_branches_past_blocks_that_only_jump(source):
    blocks = optimized_main(source).blocks[1:]

    assert not list(filter(only_passes_control_on, blocks)), (
        "a branch into a block that only jumps on should go straight to its target"
    )


def callees_of(source):
    return [i.callee for i in instructions_of(optimized_main(source)) if isinstance(i, Call)]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "create b 2 allot : main b c@ b 1+ c@ * ;",
            [runtime.MULTIPLY_BYTES],
            id="bytes-multiply-in-eight-steps",
        ),
        pytest.param(
            "create b 4 allot : main b @ b 2 + @ * ;",
            [runtime.MULTIPLY],
            id="cells-multiply-in-full",
        ),
        pytest.param(
            "create b 4 allot : main b @ b 2 + @ um* ;",
            [runtime.MULTIPLY_TO_DOUBLE],
            id="one-call-gives-both-cells-of-a-double",
        ),
        pytest.param(
            "create b 2 allot : main b @ 75 um* ;",
            [runtime.MULTIPLY_BY_BYTE_TO_DOUBLE],
            id="double-of-a-cell-and-a-constant-below-256-in-eight-steps",
        ),
        pytest.param(
            "create b 3 allot : main b c@ b 1+ @ um* ;",
            [runtime.MULTIPLY_BY_BYTE_TO_DOUBLE],
            id="double-of-a-byte-and-a-cell-in-eight-steps",
        ),
        pytest.param(
            "create b 4 allot : main b @ 300 um* ;",
            [runtime.MULTIPLY_TO_DOUBLE],
            id="double-of-a-cell-and-a-constant-above-255-in-full",
        ),
        pytest.param(
            "create b 4 allot : main b @ b 2 + @ u/mod ;",
            [runtime.DIVIDE],
            id="one-call-gives-quotient-and-remainder",
        ),
        pytest.param(
            "create b 4 allot : main b @ b 2 + @ u/ ;",
            [runtime.DIVIDE],
            id="quotient-alone",
        ),
        pytest.param(
            "create b 4 allot : main b @ b 2 + c@ umod ;",
            [runtime.DIVIDE_BY_BYTE],
            id="byte-divisor",
        ),
        pytest.param(
            "create b 4 allot : main b @ 7 u/mod ;",
            [runtime.DIVIDE_BY_SMALL],
            id="small-divisor",
        ),
        pytest.param(
            "create b 4 allot : main b c@ b 1+ c@ u/mod ;",
            [runtime.DIVIDE_BYTES],
            id="byte-by-byte",
        ),
        pytest.param(
            "create b 4 allot : main b c@ b 1+ c@ 7 and 1+ u/mod ;",
            [runtime.DIVIDE_BYTE_BY_SMALL],
            id="byte-by-small",
        ),
        pytest.param("create b 2 allot : main b @ 10 * ;", [], id="literal-multiplier"),
        pytest.param("create b 2 allot : main b @ 16 u/ ;", [], id="power-of-two-divisor"),
        pytest.param("create b 2 allot : main b @ 16 umod ;", [], id="power-of-two-modulus"),
        pytest.param(
            "create b 1 allot : main b c@ 63 and 1000 um* ;",
            [],
            id="double-product-known-to-fit-a-cell",
        ),
    ],
)
def test_optimize_calls_the_fastest_routine_the_ranges_allow(source, expected):
    assert callees_of(source) == expected, (
        "optimize should call a runtime routine only where shifts and adds will "
        "not do, and the fastest one that takes arguments this large"
    )


def test_optimize_leaves_no_multiplication_or_division_for_code_generation():
    source = "create b 4 allot : main b @ b 2 + @ 2dup * rot rot 2dup u/mod 2swap um* ;"
    ops = {i.op for i in instructions_of(optimized_main(source)) if isinstance(i, Binary)}

    assert not ops & {"mul", "mulhi", "udiv", "umod"}, (
        "every multiplication and division should become shifts, adds or a call"
    )


def constants_and_sums(source):
    main = optimize(lower(parse(source))).functions["main"]
    items = [item for block in main.blocks for item in block.instructions]
    places = [item.value for item in items if isinstance(item, Const) and not isinstance(item.value, int)]
    sums = [item.op for item in items if isinstance(item, Binary) and item.op in ("add", "sub")]
    return places, sums


@pytest.mark.parametrize(
    ("source", "places", "sums"),
    [
        pytest.param("create b 8 allot : main b 3 + c@ ;", [Offset("data:b", 3)], [], id="label-plus-number"),
        pytest.param("create b 8 allot : main 3 b + c@ ;", [Offset("data:b", 3)], [], id="number-plus-label"),
        pytest.param("create b 8 allot : main b 3 + 2 + c@ ;", [Offset("data:b", 5)], [], id="two-steps"),
        pytest.param("create b 8 allot : main b 5 + 2 - c@ ;", [Offset("data:b", 3)], [], id="a-step-back"),
        pytest.param("create b 8 allot : main b 5 + 5 - c@ ;", ["data:b"], [], id="back-to-the-label"),
        pytest.param(
            "create b 8 allot : main b c@ b + c@ ;",
            ["data:b", "data:b"],
            ["add"],
            id="a-value-read-at-run-time-is-still-added",
        ),
    ],
)
def test_label_moved_by_a_number_becomes_one_constant(source, places, sums):
    assert constants_and_sums(source) == (places, sums), (
        "an address a fixed distance from a label is known when assembling "
        "and should cost no addition when the program runs"
    )


def test_data_reached_only_at_an_offset_is_still_part_of_the_program():
    module = optimize(lower(parse("create b 8 allot : main b 3 + c@ ;")))

    assert list(module.data) == ["b"], (
        "data named only inside a label-plus-offset constant should not be dropped as unused"
    )
