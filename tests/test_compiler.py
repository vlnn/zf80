import pytest
from ir_interpreter import run_function

from zf80.compiler import DEFAULT_ORG, compile_source
from zf80.harness import run_image
from zf80.lower import lower
from zf80.parser import parse

PROGRAMS = [
    pytest.param(": main ;", (), id="empty"),
    pytest.param(": main 7 ;", (7,), id="literal"),
    pytest.param(": main 1 2 3 ;", (1, 2, 3), id="several-results"),
    pytest.param(": main 2 3 + ;", (5,), id="add"),
    pytest.param(": main 10 3 - ;", (7,), id="sub"),
    pytest.param(": main 1 2 - ;", (0xFFFF,), id="sub-wraps"),
    pytest.param(": main $ffff 1 + ;", (0,), id="add-wraps"),
    pytest.param(": main 1 2 3 rot ;", (2, 3, 1), id="stack-shuffle"),
    pytest.param(": main 5 1+ 1+ 1- ;", (6,), id="prelude-calls"),
    pytest.param(": add3 + + ; : main 1 2 3 add3 ;", (6,), id="call-with-arguments"),
    pytest.param(": pair 1 2 ; : main pair + ;", (3,), id="call-with-several-results"),
    pytest.param(
        ": sub ( a b -- d ) b a - ; : main 10 3 sub ;",
        (0xFFF9,),
        id="named-inputs",
    ),
    pytest.param(
        ": twice ( n -- n ) dup + ; : main 3 twice twice twice ;",
        (24,),
        id="same-word-called-repeatedly",
    ),
    pytest.param(": main 0 200 times i 1+ + next ;", (20100,), id="running-total"),
    pytest.param(": main 7 0 times 1+ next ;", (7,), id="zero-iterations"),
    pytest.param(": main 0 3 times dup + i + next ;", (10,), id="index-counts-down"),
    pytest.param(": main 0 3 times 4 times 1+ next next ;", (12,), id="nested-loops"),
    pytest.param(
        ": main 1 2 3 times swap next ;",
        (2, 1),
        id="loop-permutes-carried-values",
    ),
    pytest.param(
        ": main 1 2 3 4 times rot next ;",
        (2, 3, 1),
        id="loop-rotates-carried-values",
    ),
    pytest.param(
        ": bump ( n -- n ) 2 times 1+ next ; : main 5 bump bump ;",
        (9,),
        id="loop-inside-a-called-word",
    ),
    pytest.param(": main 0 300 times 1+ next ;", (300,), id="more-than-255-iterations"),
]


def compiled_results(source):
    assembly = compile_source(source)
    run = run_image(assembly.image, assembly.org)
    main = lower(parse(source)).functions["main"]
    slots = [assembly.symbols[f"slot:main.r{i}"] for i in range(main.result_count)]
    return tuple(run.word(slot) for slot in slots), run


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
def test_compiled_code_computes_the_expected_results(source, expected):
    results, _ = compiled_results(source)

    assert results == expected, (
        "compiled code should leave main's results in its result slots"
    )


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
def test_compiled_code_agrees_with_the_intermediate_form(source, expected):
    results, _ = compiled_results(source)

    assert results == run_function(lower(parse(source)), "main"), (
        "generated machine code should behave like the intermediate form it came from"
    )


@pytest.mark.parametrize(
    ("source", "expected_hl"),
    [
        pytest.param(": main 7 ;", 7, id="single-result"),
        pytest.param(": main 1 2 3 ;", 3, id="top-of-stack-of-several"),
        pytest.param(": main 0 200 times i 1+ + next ;", 0x4E84, id="running-total"),
    ],
)
def test_entry_returns_the_top_result_in_hl(source, expected_hl):
    _, run = compiled_results(source)

    assert run.registers.hl == expected_hl, (
        "the entry stub should return main's top result in HL"
    )


@pytest.mark.parametrize("org", [0x8000, 0x6000, 0xC000])
def test_compile_source_places_the_entry_at_org(org):
    assembly = compile_source(": main 42 ;", org=org)
    run = run_image(assembly.image, org)

    assert (assembly.symbols["entry"], run.registers.hl) == (org, 42), (
        "compile_source should build a working image at the requested org"
    )


def test_compile_source_defaults_to_uncontended_memory():
    assert compile_source(": main ;").org == DEFAULT_ORG == 0x8000, (
        "images should default to #8000, above the contended RAM"
    )


def test_start_calls_the_entry_then_halts_with_interrupts_off():
    assembly = compile_source(": main ;")
    start = assembly.symbols["start"] - assembly.org
    entry = assembly.symbols["entry"].to_bytes(2, "little")

    assert assembly.image[start : start + 5] == b"\xcd" + entry + b"\xf3\x76", (
        "start should be CALL entry, DI, HALT for use as a snapshot's first instruction"
    )


def test_unreachable_words_add_no_code():
    with_unused = compile_source(": unused 1 2 + ; : main 7 ;")
    without = compile_source(": main 7 ;")

    assert with_unused.image == without.image, (
        "words main cannot reach should not appear in the image"
    )
