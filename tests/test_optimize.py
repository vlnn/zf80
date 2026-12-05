import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80.ir import Binary, BranchIfZero, Call, Const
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
