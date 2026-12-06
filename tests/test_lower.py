import re

import pytest
from ir_interpreter import run_function

from zf80.errors import CompileError
from zf80.ir import BranchIfZero, Jump
from zf80.lower import lower
from zf80.parser import parse


def lowered(source):
    return lower(parse(source))


def result_of_main(source):
    return run_function(lowered(source), "main")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main ;", (), id="empty"),
        pytest.param(": main 7 ;", (7,), id="literal"),
        pytest.param(": main 1 2 3 ;", (1, 2, 3), id="results-keep-stack-order"),
        pytest.param(": main 2 3 + ;", (5,), id="add"),
        pytest.param(": main 10 3 - ;", (7,), id="sub"),
        pytest.param(": main 1 2 - ;", (0xFFFF,), id="sub-wraps"),
        pytest.param(": main $ffff 1 + ;", (0,), id="add-wraps"),
        pytest.param(": main 1 dup ;", (1, 1), id="dup"),
        pytest.param(": main 1 2 drop ;", (1,), id="drop"),
        pytest.param(": main 1 2 swap ;", (2, 1), id="swap"),
        pytest.param(": main 1 2 over ;", (1, 2, 1), id="over"),
        pytest.param(": main 1 2 3 rot ;", (2, 3, 1), id="rot"),
        pytest.param(": MAIN 1 DUP + ;", (2,), id="case-insensitive"),
    ],
)
def test_lower_preserves_core_word_semantics(source, expected):
    assert result_of_main(source) == expected, (
        "lowered code should compute what the stack code describes"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main 5 1+ ;", (6,), id="1+"),
        pytest.param(": main 5 1- ;", (4,), id="1-"),
        pytest.param(": main 1 2 nip ;", (2,), id="nip"),
        pytest.param(": main 1 2 tuck ;", (2, 1, 2), id="tuck"),
        pytest.param(": main 1 2 2dup ;", (1, 2, 1, 2), id="2dup"),
        pytest.param(": main 1 2 3 2drop ;", (1,), id="2drop"),
    ],
)
def test_lower_provides_prelude_words(source, expected):
    assert result_of_main(source) == expected, (
        "prelude words should be available without being defined"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            ": add3 + + ; : main 1 2 3 add3 ;",
            (6,),
            id="inputs-inferred-without-a-signature",
        ),
        pytest.param(
            ": main 1 2 3 add3 ; : add3 + + ;",
            (6,),
            id="forward-reference",
        ),
        pytest.param(
            ": pair 1 2 ; : main pair + ;",
            (3,),
            id="several-results",
        ),
        pytest.param(
            ": sub ( a b -- d ) b a - ; : main 10 3 sub ;",
            (0xFFF9,),
            id="signature-names-push-inputs",
        ),
        pytest.param(
            ": second ( a b -- b ) b ; : main 1 2 second ;",
            (2,),
            id="untouched-inputs-are-discarded",
        ),
        pytest.param(
            ": g ( a b -- c ) a + ; : main 5 7 g ;",
            (12,),
            id="names-and-stack-mix",
        ),
        pytest.param(
            ": twice ( dup -- x ) dup dup + ; : main 4 twice ;",
            (8,),
            id="signature-names-shadow-words",
        ),
        pytest.param(
            ": inc ( n -- n ) 1 + ; : main 4 inc ;",
            (5,),
            id="point-free-with-signature",
        ),
        pytest.param(
            ": noop ( a b -- ) a drop ; : main 9 1 2 noop ;",
            (9,),
            id="no-outputs",
        ),
    ],
)
def test_lower_resolves_calls_and_signatures(source, expected):
    assert result_of_main(source) == expected, (
        "calls should pass inputs and return results per the callee's signature"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(": main 0 200 times i 1+ + next ;", (20100,), id="running-total"),
        pytest.param(": main 7 0 times 1+ next ;", (7,), id="zero-iterations"),
        pytest.param(": main 0 3 times 1+ next ;", (3,), id="counts-iterations"),
        pytest.param(
            ": main 0 3 times dup + i + next ;",
            (10,),
            id="index-counts-down-to-zero",
        ),
        pytest.param(
            ": main 0 3 times 4 times 1+ next next ;",
            (12,),
            id="nested",
        ),
        pytest.param(
            ": main 0 2 times 3 times i + next next ;",
            (6,),
            id="i-is-the-innermost-index",
        ),
        pytest.param(
            ": main 1 2 3 times swap next ;",
            (2, 1),
            id="loop-carries-the-whole-stack",
        ),
        pytest.param(
            ": bump ( n -- n ) 2 times 1+ next ; : main 5 bump ;",
            (7,),
            id="loop-inside-a-called-word",
        ),
        pytest.param(
            ": main 0 3 times i + next 2 times 1+ next ;",
            (5,),
            id="consecutive-loops",
        ),
    ],
)
def test_lower_times_loops(source, expected):
    assert result_of_main(source) == expected, (
        "n TIMES … NEXT should run its body n times with I from n-1 down to 0"
    )


def test_lower_times_builds_a_loop_header_with_block_parameters():
    main = lowered(": main 0 3 times 1+ next ;").functions["main"]
    headers = [b for b in main.blocks if isinstance(b.terminator, BranchIfZero)]
    back_edges = [
        b for b in main.blocks
        if isinstance(b.terminator, Jump) and b.terminator.target == headers[0].name
    ]

    assert (len(headers), len(headers[0].params), len(back_edges)) == (1, 2, 2), (
        "a TIMES loop should have one header taking the counter and the stack, "
        "entered from before the loop and from the body"
    )


@pytest.mark.parametrize(
    ("source", "expected_words"),
    [
        pytest.param(": main ;", {"main"}, id="only-main"),
        pytest.param(": unused 1 ; : main ;", {"main"}, id="unreachable-user-word"),
        pytest.param(": main 1 1+ ;", {"main", "1+"}, id="used-prelude-word"),
        pytest.param(
            ": a b ; : b 1 ; : c 2 ; : main a ;",
            {"main", "a", "b"},
            id="transitive-calls",
        ),
    ],
)
def test_lower_keeps_only_words_reachable_from_main(source, expected_words):
    assert set(lowered(source).functions) == expected_words, (
        "lower should drop every word main cannot reach"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        pytest.param(": main nosuch ;", "unknown word 'nosuch'", id="unknown-word"),
        pytest.param(
            ": bad nosuch ; : main ;",
            "unknown word 'nosuch'",
            id="unknown-word-in-unreachable-code",
        ),
        pytest.param(": main i ;", "'I' outside a TIMES loop", id="i-outside-loop"),
        pytest.param(
            ": w ( a -- b ) + ; : main 1 w ;",
            "stack underflow at '+'",
            id="underflow-with-signature",
        ),
        pytest.param(
            ": w 3 times drop next ; : main w ;",
            "stack underflow at 'drop' inside a loop",
            id="underflow-inside-loop",
        ),
        pytest.param(
            ": main 3 times 1 next ;",
            "TIMES body changes the stack depth by 1",
            id="loop-grows-stack",
        ),
        pytest.param(
            ": main 1 2 3 times drop next ;",
            "TIMES body changes the stack depth by -1",
            id="loop-shrinks-stack",
        ),
        pytest.param(
            ": w ( -- a b ) 1 ; : main w ;",
            "'w' should leave 2 values but leaves 1",
            id="too-few-results",
        ),
        pytest.param(
            ": w ( a -- b ) 1 2 ; : main 0 w ;",
            "'w' leaves 2 values beneath its results",
            id="extra-values",
        ),
        pytest.param(
            ": w ( a b -- c ) 1 + ; : main 1 2 w ;",
            "'w' does not consume all of its inputs",
            id="point-free-word-leaves-an-input",
        ),
        pytest.param(
            ": w ( a b -- c ) swap a + ; : main 1 2 w ;",
            "'w' leaves 1 value beneath its results",
            id="reordered-input-left-behind",
        ),
        pytest.param(
            ": w ( a -- r ) 3 times 1+ dup 5 = if 9 exit then next ; : main 1 w ;",
            "'w' leaves 1 value beneath its results",
            id="exit-in-a-loop-above-an-input-the-loop-has-changed",
        ),
        pytest.param(
            ": w ( a -- r ) 3 times dup a = if 9 exit then 1+ next ; : main 1 w ;",
            "'w' leaves 1 value beneath its results",
            id="exit-in-a-loop-above-an-input-the-loop-changes-further-on",
        ),
        pytest.param(
            ": w ( a -- r ) 4 times 3 times dup a = if 9 exit then next 1+ next ; : main 1 w ;",
            "'w' leaves 1 value beneath its results",
            id="exit-in-an-inner-loop-above-an-input-the-outer-loop-changes",
        ),
        pytest.param(
            ": w ( a -- r ) 7 3 times a i = if 9 exit then next drop a ; : main 1 w ;",
            "'w' leaves 2 values beneath its results",
            id="exit-in-a-loop-above-more-than-the-inputs",
        ),
        pytest.param(
            ": w ( a a -- ) ; : main ;",
            "input name 'a' is used twice",
            id="duplicate-input-name",
        ),
        pytest.param(": a ; : a ; : main ;", "'a' is already defined", id="duplicate-word"),
        pytest.param(": nip ; : main ;", "'nip' is already defined", id="redefined-prelude-word"),
        pytest.param(": f f ; : main f ;", "recursive word 'f' needs a signature", id="recursion"),
        pytest.param(
            ": f g ; : g f ; : main f ;",
            "recursive word 'f' needs a signature",
            id="mutual-recursion",
        ),
        pytest.param(": a ;", "program has no 'main' word", id="no-main"),
        pytest.param(": main + ;", "'main' cannot take inputs", id="main-with-inputs"),
    ],
)
def test_lower_rejects_invalid_programs(source, message):
    with pytest.raises(CompileError, match=re.escape(message)):
        lowered(source)


@pytest.mark.parametrize(
    ("source", "position"),
    [
        pytest.param(": main\n  nosuch ;", (2, 3), id="unknown-word"),
        pytest.param(": a ;\n: a ;\n: main ;", (2, 3), id="duplicate-word"),
        pytest.param(": main 3\n times 1 next ;", (2, 2), id="loop-depth"),
        pytest.param(": w ( -- a ) ;\n: main w ;", (1, 3), id="wrong-result-count"),
    ],
)
def test_lower_errors_point_at_the_offending_token(source, position):
    with pytest.raises(CompileError) as raised:
        lowered(source)

    assert (raised.value.line, raised.value.column) == position, (
        "CompileError should carry the position of the token at fault"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        pytest.param(
            ": play ; : main play is tick ;",
            "'tick' is not a vector",
            id="is-with-a-name-that-is-not-a-vector",
        ),
        pytest.param(
            "vector tick ( -- ) : main play is tick ;",
            "unknown word 'play'",
            id="is-with-an-unknown-word",
        ),
        pytest.param(
            "vector tick ( -- ) create buf 2 allot : main buf is tick ;",
            "'buf' is not a word a vector can lead to",
            id="is-with-data",
        ),
        pytest.param(
            "vector tick ( -- ) vector tock ( -- ) : main tock is tick ;",
            "'tock' is not a word a vector can lead to",
            id="is-with-another-vector",
        ),
        pytest.param(
            "vector tick ( -- ) : play ( n -- ) drop ; : main play is tick ;",
            "'play' takes 1 value and leaves 0, but 'tick' takes 0 and leaves 0",
            id="is-with-a-different-signature",
        ),
        pytest.param(
            "vector wide ( a b c d -- ) : main ;",
            "vector 'wide' passes more than three values one way",
            id="vector-too-wide",
        ),
        pytest.param(
            "vector tick ( -- ) : tick ; : main ;",
            "'tick' is already defined",
            id="vector-and-word-share-a-name",
        ),
        pytest.param(
            "vector tick ( -- ) create tick 1 allot : main ;",
            "'tick' is already defined",
            id="vector-and-data-share-a-name",
        ),
    ],
)
def test_lower_rejects_vectors_used_wrongly(source, message):
    with pytest.raises(CompileError, match=re.escape(message)):
        lowered(source)
