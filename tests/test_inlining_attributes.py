import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, FAST, LEVELS, SMALL
from zf80.lower import lower
from zf80.machines import SPECTRUM_128K
from zf80.optimize import optimize
from zf80.parser import parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]
LEVELS_THAT_INLINE_EVERYTHING = [pytest.param(DEFAULT, id="O2"), pytest.param(FAST, id="O3")]

SMALL_WORD = ": twice ( n -- m ) 2* ;"
BIG_WORD = ": big ( a b -- c ) a b + a xor b and a or b xor a + b - a and b or ;"
USED_ONCE = ": main ( -- m ) 5 twice ;"
USED_TWICE = ": main ( -- c ) 1 2 big 3 4 big + ;"
COUNTS_DOWN = ": down ( n -- m ) dup if 1- down then ;"


def words_kept_as_calls(source, level, machine=None):
    module = lower(parse(source), machine) if machine else lower(parse(source))
    return set(optimize(module, level).functions) - {"main"}


def left_by_main(source, level):
    assembly = compile_source(source, level=level)
    run = run_image(assembly.image, assembly.org)
    count = lower(parse(source)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def message_for(source, machine=None):
    with pytest.raises(CompileError) as raised:
        compile_source(source, machine=machine) if machine else compile_source(source)
    return raised.value.message


@pytest.mark.parametrize("level", LEVELS_THAT_INLINE_EVERYTHING)
def test_word_with_no_attribute_is_written_into_its_caller(level):
    assert words_kept_as_calls(f"{SMALL_WORD} {USED_ONCE}", level) == set(), (
        f"-O{level.name} should write a word with no attribute into its caller"
    )


@pytest.mark.parametrize("level", ALL_LEVELS)
@pytest.mark.parametrize(
    "word, use",
    [(SMALL_WORD, USED_ONCE), (BIG_WORD, USED_TWICE)],
    ids=["small, used once", "big, used twice"],
)
def test_noinline_word_stays_a_call_at_every_level(word, use, level):
    name = word.split()[1]

    assert words_kept_as_calls(f"{word} noinline {use}", level) == {name}, (
        f"-O{level.name} should keep '{name}' a call when it is NOINLINE, "
        "however small it is and however few places use it"
    )


def test_big_word_used_twice_stays_a_call_when_code_is_to_be_small():
    assert words_kept_as_calls(f"{BIG_WORD} {USED_TWICE}", SMALL) == {"big"}, (
        "-Os should keep a word of more than eight instructions a call when two places use it"
    )


def test_inline_word_is_written_into_its_callers_when_code_is_to_be_small():
    assert words_kept_as_calls(f"{BIG_WORD} inline {USED_TWICE}", SMALL) == set(), (
        "-Os should write an INLINE word into every caller, whatever its size"
    )


@pytest.mark.parametrize("level", ALL_LEVELS)
@pytest.mark.parametrize("attribute", ["", "noinline", "inline"])
@pytest.mark.parametrize(
    "word, use, expected",
    [(SMALL_WORD, USED_ONCE, (10,)), (BIG_WORD, USED_TWICE, (8,))],
    ids=["twice", "big"],
)
def test_attribute_changes_how_a_word_is_compiled_not_what_it_computes(
    word, use, expected, attribute, level
):
    assert left_by_main(f"{word} {attribute} {use}", level) == expected, (
        f"'{attribute or 'no attribute'}' at -O{level.name} should leave what the plain word leaves"
    )


def test_noinline_word_that_calls_another_keeps_only_itself_a_call():
    source = f"{SMALL_WORD} : outer ( n -- m ) twice 1+ ; noinline : main ( -- m ) 5 outer ;"

    assert words_kept_as_calls(source, DEFAULT) == {"outer"}, (
        "a NOINLINE word should still have the words it uses written into it"
    )


def test_noinline_goes_with_a_page():
    source = f"{SMALL_WORD} bank 1 noinline {USED_ONCE}"

    assert words_kept_as_calls(source, DEFAULT, SPECTRUM_128K) == {"twice"}, (
        "a word placed in a page is a call already, and may say NOINLINE as well"
    )


@pytest.mark.parametrize(
    "source, message",
    [
        (
            f"{SMALL_WORD} inline noinline {USED_ONCE}",
            "a word cannot be both INLINE and NOINLINE",
        ),
        (
            f"{SMALL_WORD} noinline inline {USED_ONCE}",
            "a word cannot be both INLINE and NOINLINE",
        ),
        (
            f"{COUNTS_DOWN} inline : main ( -- m ) 3 down ;",
            "'down' calls itself and cannot be INLINE",
        ),
        (
            ": f ( a b c d -- e ) + + + ; noinline : main 1 2 3 4 f ;",
            "'f' is NOINLINE and passes more than three values one way",
        ),
    ],
)
def test_attributes_that_cannot_be_honoured_are_rejected(source, message):
    assert message_for(source) == message, f"the compiler should say: {message}"


@pytest.mark.parametrize("placement", ["bank 1", "window 1"])
@pytest.mark.parametrize("order", ["{placement} inline", "inline {placement}"])
def test_inline_is_rejected_on_a_word_that_runs_with_a_page_of_its_own(placement, order):
    attributes = order.format(placement=placement)
    source = f"{SMALL_WORD} {attributes} {USED_ONCE}"

    assert message_for(source, SPECTRUM_128K) == (
        "a word that runs with a page of its own stays a call; it cannot also say INLINE"
    ), f"'{attributes}' should be rejected: such a word is entered through its page"


def attributes_of(source):
    word = parse(source).definitions[0]
    return word.bank, word.resident, word.window, word.inlining


@pytest.mark.parametrize(
    "attribute",
    ["inline", "noinline", "NOINLINE", "resident", "bank 1", "window 1", "bank 1 noinline"],
)
def test_attribute_fused_to_the_semicolon_reads_as_one_after_it(attribute):
    spaced = f": twice ( n -- m ) 2* ; {attribute}"
    fused = f": twice ( n -- m ) 2* ;{attribute}"
    assert attributes_of(fused) == attributes_of(spaced), (
        f";{attribute} should say what ; {attribute} says"
    )


def test_fused_attribute_ends_the_definition_before_it():
    source = ": twice ( n -- m ) 2* ;noinline : main ( -- m ) 5 twice ;"
    assert left_by_main(source, DEFAULT) == (10,), ";noinline should end twice, so main doubles 5"


@pytest.mark.parametrize("word", [";twice", ";inlined", ";;"])
def test_word_that_only_starts_with_a_semicolon_is_left_whole(word):
    assert message_for(f": main ( -- ) {word} ;") == f"unknown word '{word}'", (
        f"{word} is not a fused attribute and should stay one word"
    )


def test_fused_attribute_is_reported_at_its_own_column():
    source = ": f ( a -- b ) 1+ ;bank : main 1 f ;"
    with pytest.raises(CompileError) as raised:
        parse(source)
    assert raised.value.column == source.index("bank") + 1, (
        "an error in a fused attribute should point after its semicolon"
    )
