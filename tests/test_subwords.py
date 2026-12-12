import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS
from zf80.lower import lower
from zf80.machines import SPECTRUM_128K
from zf80.optimize import optimize
from zf80.parser import parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]

HELPER = ": helper ( n -- k ) 2* ;"


def left_by_main(source, level=DEFAULT):
    assembly = compile_source(source, level=level)
    run = run_image(assembly.image, assembly.org)
    count = lower(parse(source)).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def message_for(source):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    return raised.value.message


def words_kept_as_calls(source):
    return set(optimize(lower(parse(source)), DEFAULT).functions) - {"main"}


@pytest.mark.parametrize(
    ("source", "left", "why"),
    [
        (
            f": run ( n -- k ) {HELPER} helper 1+ ; : main ( -- n ) 5 run ;",
            (11,),
            "a word should reach a word defined in its body by the plain name",
        ),
        (
            ": outer ( -- n ) 2 : internal1 ( -- x ) 234 ; : internal2 ( -- y ) 543 ; internal1 + internal2 - ; : main ( -- n ) outer ;",
            (-307 % 0x10000,),
            "subwords should be defined anywhere in a body and leave the rest of it as it reads",
        ),
        (
            f": run ( n -- k ) helper 1+ {HELPER} ; : main ( -- n ) 5 run ;",
            (11,),
            "a subword should be usable above its definition",
        ),
        (
            ": run ( n -- k ) : twice ( n -- k ) once once ; : once ( n -- k ) 1+ ; twice 1+ ; : main ( -- n ) 5 run ;",
            (8,),
            "a subword should reach the subwords beside it",
        ),
        (
            f": run ( n -- k ) : outer ( n -- k ) {HELPER} helper 1+ ; outer ; : main ( -- n ) 5 run ;",
            (11,),
            "a subword should have subwords of its own",
        ),
        (
            ": run ( n -- k ) : aside ( n -- k ) 3 * ; : outer ( n -- k ) : inner ( n -- k ) aside 1+ ; inner ; outer ; : main ( -- n ) 5 run ;",
            (16,),
            "a subword's subword should reach what stands beside the word over it",
        ),
        (
            ": twice ( n -- k ) 2* ; : run ( n -- k ) : helper ( n -- k ) twice 1+ ; helper ; : main ( -- n ) 5 run ;",
            (11,),
            "a subword should reach the words outside by their plain names",
        ),
        (
            ": twice ( n -- k ) 2* ; : run ( n -- k ) : twice ( n -- k ) 3 * ; twice ; : main ( -- a b ) 5 twice 5 run ;",
            (10, 15),
            "in a word its own subword should be meant before a word of the same name outside",
        ),
        (
            ": run ( n -- k ) : step ( n -- k ) 1+ ; : outer ( n -- k ) : step ( n -- k ) 2* ; step ; outer ; : main ( -- n ) 5 run ;",
            (10,),
            "the nearest subword of a name should be the one meant",
        ),
        (
            ": a ( n -- k ) : step ( n -- k ) 1+ ; step ; : b ( n -- k ) : step ( n -- k ) 2* ; step ; : main ( -- x y ) 5 a 5 b ;",
            (6, 10),
            "two words should each keep a subword of the same name",
        ),
        (
            f": run ( n -- k ) {HELPER} helper ; : main ( -- n ) 5 run.helper ;",
            (10,),
            "a subword should be reached from outside as word.subword",
        ),
        (
            f"module m : run ( n -- k ) {HELPER} helper side + ; : side ( -- n ) 1 ; end : main ( -- a b ) 5 m.run 5 m.run.helper ;",
            (11, 10),
            "a subword in a module should reach the module's words, and be reached from outside as module.word.subword",
        ),
        (
            "module m : step ( n -- k ) 1+ ; : run ( n -- k ) : step ( n -- k ) 2* ; step ; end : main ( -- a b ) 5 m.step 5 m.run ;",
            (6, 10),
            "a subword should be meant before a word of its module of the same name",
        ),
        (
            "module m 0 value hits : run ( -- n ) : count ( -- ) 1 +to hits ; count count hits ; end : main ( -- n ) m.run ;",
            (2,),
            "a subword should store in a value of its module by the plain name",
        ),
        (
            f"module m public: run ; : run ( n -- k ) {HELPER} helper ; end : main ( -- a b ) 5 run 5 m.run.helper ;",
            (10, 10),
            "a public word should keep its subwords, named module.word.subword all the same",
        ),
        (
            f"module m : run ( n -- k ) {HELPER} helper ; end module m : more ( n -- k ) run.helper 1+ ; end : main ( -- n ) 5 m.more ;",
            (11,),
            "a module opened again should reach a subword it defined before as word.subword",
        ),
        (
            ": get ( n -- k ) : n ( -- k ) 5 ; n 1+ ; : main ( -- k ) 1 get ;",
            (2,),
            "an input should be meant before a subword",
        ),
        (
            ": run ( n -- k ) : down ( n -- k ) dup 0= if exit then 1- down ; down ; : main ( -- n ) 3 run ;",
            (0,),
            "a subword should call itself by its plain name",
        ),
        (
            ": run ( n -- k ) : dup ( n -- k ) 1+ ; dup ; : main ( -- a b ) 5 run 5 dup + ;",
            (6, 10),
            "a word may give a core word's name to a subword, for itself only",
        ),
        (
            ": run ( n -- k ) : double ( n -- k ) 2* ; : set ( -- ) double is op ; set op ; vector op ( n -- k ) : main ( -- n ) 5 run ;",
            (10,),
            "IS should take a subword for a vector",
        ),
        (
            ": run ( n -- k ) ( twice the number ) : helper ( n -- k ) ( doubles ) 2* ; helper ; : main ( -- n ) 5 run ;",
            (10,),
            "comments in brackets should be skipped in a body with subwords as in any other",
        ),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_subword_is_known_in_its_word(source, left, why, level):
    assert left_by_main(source, level) == left, why


@pytest.mark.parametrize(
    ("source", "kept", "why"),
    [
        (
            ": one ( n -- k ) : helper ( n -- k ) 1+ ; helper ; noinline : main ( -- n ) 5 one ;",
            {"one"},
            "a word's attribute should be its own and not its subwords'",
        ),
        (
            ": one ( n -- k ) : helper ( n -- k ) 1+ ; noinline helper ; : main ( -- n ) 5 one ;",
            {"one.helper"},
            "a subword should take an attribute of its own",
        ),
        (
            "module m : one ( n -- k ) : helper ( n -- k ) 1+ ; helper ; end noinline : main ( -- n ) 5 m.one ;",
            {"m.one", "m.one.helper"},
            "a module's attribute should apply to the subwords of its words too",
        ),
    ],
)
def test_attributes_reach_the_words_they_are_said_of(source, kept, why):
    assert words_kept_as_calls(source) == kept, why


@pytest.mark.parametrize(
    ("words", "banks", "why"),
    [
        (
            ": a ( -- n ) : b ( -- n ) 2 ; b ;",
            {"m.a": 1, "m.a.b": 1},
            "BANK on a module should place the subwords of its words",
        ),
        (
            ": a ( -- n ) : b ( -- n ) 2 ; bank 3 b ;",
            {"m.a": 1, "m.a.b": 3},
            "a subword's own BANK should win over the module's",
        ),
    ],
)
def test_module_placement_reaches_subwords(words, banks, why):
    source = f"module m {words} end bank 1 noinline : main ( -- n ) m.a ;"
    assert lower(parse(source), SPECTRUM_128K).banks == banks, why


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            ": main ( -- ) a ; : b ( -- ) : a ( -- ) ; ;",
            "unknown word 'a'; word 'b' has one, reached as b.a",
        ),
        (
            "module m : b ( -- ) : a ( -- ) ; ; end : main ( -- ) a ;",
            "unknown word 'a'; word 'm.b' has one, reached as m.b.a",
        ),
        (
            ": outer ( n -- k ) : inner ( -- k ) n ; inner ; : main ( -- n ) 1 outer ;",
            "unknown word 'n'",
        ),
        (": a ( -- n ) 1 : b ( -- n ) 2 ; : main ( -- n ) a b ;", "definition of 'a' is not closed with ';'"),
        (": main ( -- ) : a ( -- ) ;", "definition of 'main' is not closed with ';'"),
        ("module m : a ( -- ) : b ( -- ) ; end", "'END' inside a definition; is a ';' missing?"),
        (
            ": main ( n -- ) n if : a ( -- ) ; then ;",
            "':' inside IF or a loop; a subword is defined straight in a word's body",
        ),
        (
            ": main ( -- ) 3 times : a ( -- ) ; next ;",
            "':' inside IF or a loop; a subword is defined straight in a word's body",
        ),
        (": w ( -- ) : a ( -- ) ; : a ( -- ) ; ; : main ( -- ) ;", "'w.a' is already defined"),
        (": main ( -- ) : 5 ( -- ) ; ;", "a name cannot be a number"),
        (
            "module m public: a.b ; : a ( -- ) : b ( -- ) ; ; end : main ( -- ) ;",
            "'a.b' is a subword and cannot be made public",
        ),
    ],
)
def test_subwords_misused_are_rejected(source, message):
    assert message_for(source) == message, f"{source!r} should be rejected with {message!r}"
