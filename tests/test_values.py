import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS
from zf80.lower import lower
from zf80.machines import SPECTRUM_48K, SPECTRUM_128K
from zf80.parser import parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]


def left_by_main(source, level=DEFAULT, machine=SPECTRUM_48K):
    assembly = compile_source(source, level=level, machine=machine)
    run = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    count = lower(parse(source), machine).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def message_for(source):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    return raised.value.message


@pytest.mark.parametrize(
    ("source", "left", "why"),
    [
        ("7 value lives : main ( -- n ) lives ;", (7,), "a value's name should leave what it holds"),
        ("-1 value step : main ( -- n ) step ;", (0xFFFF,), "a value should start as the number before VALUE"),
        ("$1234 value wide : main ( -- n ) wide ;", (0x1234,), "a value should hold a whole cell"),
        ("0 value score : main ( -- n ) 5 to score score ;", (5,), "TO should store in the value"),
        ("3 value score : main ( -- n ) 4 +to score score ;", (7,), "+TO should add to the value"),
        ("3 value score : main ( -- n ) -1 +to score score ;", (2,), "+TO should add a negative number"),
        (
            "1 value a 2 value b : main ( -- x y ) a b to a to b a b ;",
            (2, 1),
            "two values should be stored apart",
        ),
        (
            "0 value n : bump ( -- ) 1 +to n ; : main ( -- m ) 3 times bump next n ;",
            (3,),
            "a value should keep what another word stored in it",
        ),
        (
            "0 value total : main ( -- m ) 4 times i +to total next total ;",
            (6,),
            "+TO should add up inside a loop",
        ),
        (
            "5 value v : later ( -- n ) v ; : main ( -- n ) 9 to v later ;",
            (9,),
            "a word should read a value as it is when the word runs",
        ),
        (
            "2 constant two two value pair : main ( -- n ) pair ;",
            (2,),
            "a value should start as a constant defined before it",
        ),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_value_holds_a_cell_that_its_name_leaves(source, left, why, level):
    assert left_by_main(source, level) == left, why


def test_value_named_before_it_is_defined_is_known():
    source = ": main ( -- n ) 1 +to late late ; 41 value late"
    assert left_by_main(source) == (42,), "a value should be usable above its definition"


def test_value_in_a_page_is_read_by_a_word_with_that_page():
    source = "7 value deep bank 1 : get ( -- n ) 1 +to deep deep ; bank 1 : main ( -- n ) get ;"
    assert left_by_main(source, machine=SPECTRUM_128K) == (8,), (
        "a value with BANK 1 should live in page 1 and be reached from a word there"
    )


def test_value_costs_what_a_variable_fetched_costs():
    with_value = compile_source("0 value n : main ( -- m ) 5 to n 2 +to n n ;")
    with_variable = compile_source("variable n : main ( -- m ) 5 n ! n @ 2 + n ! n @ ;")
    assert len(with_value.image) == len(with_variable.image), (
        "a value should compile to the code of a variable stored and fetched"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (": main ( -- ) 1 to ;", "TO needs the name of a value after it"),
        (": main ( -- ) 1 +to ;", "+TO needs the name of a value after it"),
        (": main ( -- ) 1 to 2 ;", "TO needs the name of a value after it"),
        ("variable v : main ( -- ) 1 to v ;", "'v' is not a value, so TO cannot store in it"),
        ("create v 0 , : main ( -- ) 1 +to v ;", "'v' is not a value, so +TO cannot store in it"),
        (": main ( -- ) 1 to nothing ;", "'nothing' is not a value, so TO cannot store in it"),
        (
            "0 value n : f ( n -- ) 1 to n ; : main ( -- ) 2 f ;",
            "'n' is an input of this word, so TO cannot store in it",
        ),
        ("0 value n : main ( -- ) to n ;", "stack underflow at 'to'"),
        ("0 value n : n ( -- ) ; : main ( -- ) ;", "'n' is already defined"),
        ("0 value dup : main ( -- ) ;", "'dup' is a core word and cannot be defined again"),
        ("0 value", "VALUE needs a name"),
        ("0 value 5", "a name cannot be a number"),
        ("0 value to : main ( -- ) ;", "'to' cannot be used as a name"),
        ("7 : main ( -- ) ;", "expected CONSTANT or VALUE after a number outside a definition"),
    ],
)
def test_value_misused_is_rejected(source, message):
    assert message_for(source) == message, f"{source!r} should be refused with: {message}"


@pytest.mark.parametrize(
    ("source", "left"),
    [
        ("create t 1 c, 5 value v : main ( -- n m ) v t c@ ;", (5, 1)),
        ("create t 1 c, 5 constant five : main ( -- n m ) five t c@ ;", (5, 1)),
        ("3 constant three create t 1 , three value v : main ( -- n m ) v t @ ;", (3, 1)),
        ("create t 4 allot 6 value v : main ( -- n ) v ;", (6,)),
    ],
)
def test_number_that_starts_a_value_or_constant_ends_the_data_before_it(source, left):
    assert left_by_main(source) == left, (
        "a number followed by VALUE or CONSTANT should start that, not join the CREATE above"
    )
