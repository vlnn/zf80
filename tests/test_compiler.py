import pytest
from ir_interpreter import run_function
from programs import PROGRAMS

from zf80.compiler import DEFAULT_ORG, compile_source
from zf80.harness import run_image
from zf80.lower import lower
from zf80.parser import parse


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


@pytest.mark.parametrize(
    ("source", "included"),
    [
        pytest.param(": main 1 2 + ;", [], id="no-arithmetic-routines-needed"),
        pytest.param(
            "create b 4 allot : main b @ b 2 + @ * ;",
            ["word:runtime multiply"],
            id="multiply",
        ),
        pytest.param(
            "create b 4 allot : main b @ b 2 + @ 2dup * rot rot u/mod ;",
            ["word:runtime divide", "word:runtime multiply"],
            id="multiply-and-divide",
        ),
    ],
)
def test_only_the_routines_a_program_calls_are_included(source, included):
    symbols = compile_source(source).symbols

    routines = sorted(
        name for name in symbols if name.startswith("word:runtime") and "." not in name
    )

    assert routines == included, (
        "a runtime routine should be part of the image only when something calls it"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "create v 8 allot : main $ffff v ! 1 v 2 + ! v @ 0 v 2 + @ 0 d+ ;",
            (0, 1),
            id="carry",
        ),
        pytest.param(
            "create v 8 allot : main 5 v ! 1 v 2 + ! v @ 0 v 2 + @ 0 d+ ;",
            (6, 0),
            id="no-carry",
        ),
        pytest.param(
            "create v 8 allot : main 0 v ! 1 v 2 + ! v @ 9 v 2 + @ 0 d- ;",
            (0xFFFF, 8),
            id="borrow",
        ),
        pytest.param(
            "create v 8 allot : main 3 v ! 1 v 2 + ! v @ 9 v 2 + @ 0 d- ;",
            (2, 9),
            id="no-borrow",
        ),
    ],
)
def test_slot_only_code_carries_between_the_cells_of_a_double(mocker, source, expected):
    mocker.patch("zf80.codegen.placed", return_value=None)

    results, _ = compiled_results(source)

    assert results == expected, (
        "code that keeps every value in memory should still carry and borrow "
        "between the two cells of a double"
    )


def test_a_vector_is_a_jump_whose_target_starts_as_a_plain_return():
    assembly = compile_source("vector tick ( -- ) : play ( -- ) ; : main tick play is tick ;")
    at = assembly.symbols["word:tick"] - assembly.org
    unset = assembly.symbols["vector unset"]

    assert (
        assembly.image[at : at + 3],
        assembly.symbols["vector:tick"] - assembly.org,
        assembly.image[unset - assembly.org],
    ) == (b"\xc3" + unset.to_bytes(2, "little"), at + 1, 0xC9), (
        "a vector should be JP nn at its word label, its operand labelled for "
        "IS to patch and first pointing at a RET"
    )


def test_a_program_without_vectors_carries_no_vector_code():
    symbols = compile_source(": main 1 ;").symbols

    assert not [name for name in symbols if name.startswith("vector")], (
        "the return a fresh vector points at should exist only when a vector does"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("create v 4 allot : main $9000 v ! $8000 v 2 + ! v @ v 2 + @ u< ;", (0,), id="above"),
        pytest.param("create v 4 allot : main $8000 v ! $9000 v 2 + ! v @ v 2 + @ u< ;", (0xFFFF,), id="below"),
        pytest.param("create v 4 allot : main 5 v ! $ffff v 2 + ! v @ v 2 + @ u< ;", (0xFFFF,), id="below-minus-one"),
        pytest.param("create v 4 allot : main 7 v ! 7 v 2 + ! v @ v 2 + @ u< ;", (0,), id="equal"),
    ],
)
def test_slot_only_code_compares_unsigned(mocker, source, expected):
    mocker.patch("zf80.codegen.placed", return_value=None)

    results, _ = compiled_results(source)

    assert results == expected, (
        "code that keeps every value in memory should order cells as "
        "unsigned numbers for U<"
    )
