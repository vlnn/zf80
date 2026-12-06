import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS
from zf80.lower import lower
from zf80.machines import SPECTRUM_48K, SPECTRUM_128K
from zf80.parser import parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]
LENGTH = ": length ( addr -- n ) 0 swap begin dup c@ while 1+ swap 1+ swap repeat drop ; "


def left_by_main(source, level=DEFAULT, machine=SPECTRUM_48K):
    assembly = compile_source(source, level=level, machine=machine)
    run = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    count = lower(parse(source), machine).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


@pytest.mark.parametrize(
    ("source", "left", "why"),
    [
        (': main ( -- c ) z" abc" c@ ;', (97,), "a string in a word should leave the address of its first character"),
        (': main ( -- c ) z" abc" 2 + c@ ;', (99,), "the characters should follow one another"),
        (': main ( -- c ) z" abc" 3 + c@ ;', (0,), "a zero byte should end the string"),
        (': main ( -- c ) z"  two  words " 6 + c@ ;', (119,), "spaces inside the quotes should be kept"),
        (LENGTH + ': main ( -- n ) z" hello" length ;', (5,), "a string should be passed on like any address"),
        (LENGTH + ': main ( -- a b ) z" one" length z" three" length ;', (3, 5), "two strings should be two pieces of data"),
        (
            LENGTH + ': pick ( flag -- addr ) if z" yes" else z" no way" then ; : main ( -- a b ) 1 pick length 0 pick length ;',
            (3, 6),
            "each side of an IF should be able to leave its own string",
        ),
        (': main ( -- flag ) z" same" z" same" = ;', (0xFFFF,), "one text written twice should be stored once"),
        (': main ( -- flag ) z" same" z" Same" = ;', (0,), "texts that differ in case should be two strings"),
        (
            'create t z" abc" : main ( -- flag ) t z" abc" = ;',
            (0,),
            "a string in a word should not be taken from named data that may be written to",
        ),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_string_in_a_word_leaves_the_address_of_its_characters(source, left, why, level):
    assert left_by_main(source, level) == left, why


def test_string_in_a_word_takes_the_room_of_its_characters_once():
    once = compile_source(LENGTH + ': main ( -- n ) z" abcdefghij" length ;')
    named = compile_source(LENGTH + 'create s z" abcdefghij" : main ( -- n ) s length ;')
    assert len(once.image) == len(named.image), (
        "a string in a word should cost what the same string under a name costs"
    )


def test_string_in_a_word_that_is_never_reached_takes_no_room():
    without = compile_source(": main ( -- n ) 1 ;")
    unused = compile_source(': banner ( -- addr ) z" a long text nobody asks for" ; : main ( -- n ) 1 ;')
    assert len(unused.image) == len(without.image), (
        "the string of a word main cannot reach should be dropped with the word"
    )


def test_string_in_a_word_in_a_page_is_reached_from_there():
    source = ': third ( -- c ) z" abc" 2 + c@ ; bank 1 : main ( -- c ) third ;'
    assert left_by_main(source, machine=SPECTRUM_128K) == (99,), (
        "a word in a RAM page should reach its string, which stays in memory that is always there"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (': main ( -- ) z" abc" ;', "'main' leaves 1 value beneath its results"),
        (': main ( -- a ) z" abc ;', "unknown word 'z\"'"),
    ],
)
def test_string_in_a_word_misused_is_rejected(source, message):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    assert raised.value.message == message, f"{source!r} should be refused with: {message}"
