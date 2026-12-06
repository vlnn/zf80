import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS, SMALL
from zf80.lower import lower
from zf80.machines import SPECTRUM_48K, SPECTRUM_128K
from zf80.optimize import optimize
from zf80.parser import parse

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]
BIG = "a b + a xor b and a or b xor a + b - a and b or"


def left_by_main(source, level=DEFAULT, machine=SPECTRUM_48K):
    assembly = compile_source(source, level=level, machine=machine)
    run = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    count = lower(parse(source), machine).functions["main"].result_count
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(count))


def message_for(source):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    return raised.value.message


def words_kept_as_calls(source, level=DEFAULT, machine=SPECTRUM_48K):
    return set(optimize(lower(parse(source), machine), level).functions) - {"main"}


@pytest.mark.parametrize(
    ("source", "left", "why"),
    [
        (
            "module m : helper ( n -- k ) 2* ; : run ( n -- k ) helper 1+ ; end : main ( -- n ) 5 m.run ;",
            (11,),
            "a word of a module should be reached from outside as module.word, and its siblings by their plain names",
        ),
        (
            "module a : step ( n -- k ) 1+ ; end module b : step ( n -- k ) 2* ; end : main ( -- x y ) 5 a.step 5 b.step ;",
            (6, 10),
            "two modules should each keep a word of the same name",
        ),
        (
            ": twice ( n -- k ) 2* ; module m : twice ( n -- k ) 3 * ; : run ( n -- k ) twice ; end : main ( -- x y ) 5 twice 5 m.run ;",
            (10, 15),
            "inside a module its own word should be meant before one of the same name outside",
        ),
        (
            ": twice ( n -- k ) 2* ; module m : run ( n -- k ) twice 1+ ; end : main ( -- n ) 5 m.run ;",
            (11,),
            "a module should reach the words outside it by their plain names",
        ),
        (
            "module m public: run ; : helper ( n -- k ) 2* ; : run ( n -- k ) helper 1+ ; end : main ( -- n ) 5 run ;",
            (11,),
            "a public word should go by its plain name everywhere and still reach its private siblings",
        ),
        (
            "module m : run ( n -- k ) later 1+ ; : later ( n -- k ) 2* ; end : main ( -- n ) 5 m.run ;",
            (11,),
            "a word of a module should be usable above its definition",
        ),
        (
            "module m 0 value count : bump ( -- ) 1 +to count ; end : main ( -- a b ) m.bump m.bump m.count 7 to m.count m.count ;",
            (2, 7),
            "a value of a module should be read and stored inside by its plain name and outside as module.value",
        ),
        (
            "module m variable v : put ( n -- ) v ! ; end : main ( -- n ) 9 m.put m.v @ ;",
            (9,),
            "a variable of a module should be private to it",
        ),
        (
            "module m 3 constant three bytes: t three three ; : sum ( -- n ) t c@ t 1+ c@ + three + ; end : main ( -- a b ) m.sum m.three ;",
            (9, 3),
            "a constant of a module should fill its data and be used in its words",
        ),
        (
            "module m 2 constant wide : sum ( -- n ) 0  0 3 for x by wide  x +  next ; end : main ( -- n ) m.sum ;",
            (6,),
            "BY should take a constant of the module",
        ),
        (
            "module m vector op ( n -- k ) : double ( n -- k ) 2* ; : set ( -- ) double is op ; : run ( n -- k ) op ; end : main ( -- n ) m.set 5 m.run ;",
            (10,),
            "a vector of a module should be set and called inside it by its plain name",
        ),
        (
            "module m 5 value n : get ( n -- k ) n 1+ ; end : main ( -- k ) 1 m.get ;",
            (2,),
            "an input should be meant before a name of the module",
        ),
        (
            "module m : a ( -- n ) 1 ; end module m : b ( -- n ) a 1+ ; end : main ( -- n ) m.b ;",
            (2,),
            "a module opened again should see what it defined before",
        ),
        (
            "module m : dup ( n -- k ) 1+ ; : run ( n -- k ) dup ; end : main ( -- a b ) 5 m.run 5 dup + ;",
            (6, 10),
            "a module may give a core word's name to a word of its own, for itself only",
        ),
        (
            (
                "module m public: three count t op ; 3 constant three 4 value count bytes: t 5 ; "
                "vector op ( -- n ) : six ( -- n ) 6 ; : set ( -- ) six is op ; end "
                "three value copy : main ( -- a b c d e ) m.set three count t c@ op copy ;"
            ),
            (3, 4, 5, 6, 3),
            "a constant, a value, data and a vector should each be made public like a word",
        ),
        (
            "module m 3 constant three end module m bytes: t three ; : get ( -- n ) t c@ three + ; end : main ( -- n ) m.get ;",
            (6,),
            "a module opened again should fill data with a constant it defined before",
        ),
        (
            "module m 3 constant three end m.three constant also bytes: t m.three also ; : main ( -- n ) t c@ t 1+ c@ + ;",
            (6,),
            "a module's constant should be usable outside by its full name wherever a number is",
        ),
        (
            'module m public: greeting ; : greeting ( -- addr ) z" hi" ; end : main ( -- c ) greeting c@ ;',
            (104,),
            "a string in a word of a module should work as anywhere",
        ),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_module_keeps_its_names_to_itself(source, left, why, level):
    assert left_by_main(source, level) == left, why


def test_module_data_goes_by_its_qualified_name_in_the_symbols():
    assembly = compile_source("module m variable v end : main ( -- n ) m.v @ ;")
    assert "data:m.v" in assembly.symbols, "the map should name a module's data module.name"


@pytest.mark.parametrize(
    ("ending", "kept"),
    [
        ("end", set()),
        ("end noinline", {"m.one", "m.two"}),
    ],
)
def test_module_attribute_applies_to_each_of_its_words(ending, kept):
    source = f"module m : one ( n -- k ) 1+ ; : two ( n -- k ) 2* ; {ending} : main ( -- n ) 5 m.one m.two ;"
    assert words_kept_as_calls(source) == kept, (
        f"{ending!r} should keep exactly {sorted(kept)} as calls"
    )


def test_module_inline_overrides_the_size_rule_for_its_words():
    plain = f"module m : big ( a b -- c ) {BIG} ; end : main ( -- c ) 1 2 m.big 3 4 m.big + ;"
    said = plain.replace("end :", "end inline :")
    assert words_kept_as_calls(plain, SMALL) == {"m.big"}, "-Os should keep a big word used twice a call"
    assert words_kept_as_calls(said, SMALL) == set(), "INLINE on the module should inline it all the same"


@pytest.mark.parametrize(
    ("words", "ending", "banks", "resident", "why"),
    [
        (": a ( -- n ) 1 ; : b ( -- n ) 2 ;", "end bank 1", {"m.a": 1, "m.b": 1}, set(), "BANK on a module should place each of its words"),
        (": a ( -- n ) 1 ; : b ( -- n ) 2 ; resident", "end bank 1", {"m.a": 1}, {"m.b"}, "a word's own RESIDENT should win over the module's BANK"),
        (": a ( -- n ) 1 ; : b ( -- n ) 2 ; bank 3", "end bank 1", {"m.a": 1, "m.b": 3}, set(), "a word's own BANK should win over the module's"),
        (": a ( -- n ) 1 ; : b ( -- n ) 2 ; inline", "end bank 1", {"m.a": 1}, set(), "a word that says INLINE should not be given the module's page"),
        ("7 constant b : a ( -- n ) b ;", "end bank 1", {"m.a": 1}, set(), "a constant should not be placed with the module's words"),
        (": a ( -- n ) 1 ; : b ( -- n ) 2 ;", "end resident", {}, {"m.a", "m.b"}, "RESIDENT on a module should keep each of its words resident"),
    ],
)
def test_module_placement_applies_to_words_that_say_nothing_else(words, ending, banks, resident, why):
    source = f"module m {words} {ending} : main ( -- x y ) m.a m.b ;"
    lowered = lower(parse(source), SPECTRUM_128K)
    assert (lowered.banks, set(lowered.resident)) == (banks, resident), why


def test_module_in_a_page_runs_from_there():
    source = "module m 0 value hits : count ( n -- k ) 1 +to hits hits + ; end bank 1 : main ( -- n ) 5 m.count ;"
    assert left_by_main(source, machine=SPECTRUM_128K) == (6,), (
        "a word of a module placed in page 1 should be called there and reach resident data"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("module m : a ( -- ) ; end : main ( -- ) a ;", "unknown word 'a'; module 'm' has one, reached as m.a"),
        ("module m : a ( -- ) ;", "'MODULE' is not closed with 'END'"),
        ("module", "MODULE needs a name"),
        ("module 5 end", "a name cannot be a number"),
        ("module if end", "'if' cannot be used as a name"),
        ("module a module b end end", "a module cannot be inside another"),
        ("end", "END without a MODULE"),
        (": main ( -- ) ; end", "END without a MODULE"),
        ("public: main ; : main ( -- ) ;", "PUBLIC: belongs inside a module"),
        ("module m public: a end", "'PUBLIC:' is not closed with ';'"),
        ("module m public: a ; end", "'a' is made public, but module 'm' does not define it"),
        ("module m public: 5 ; end", "a name cannot be a number"),
        ("module m : a ( -- ) end", "'END' inside a definition; is a ';' missing?"),
        (": main ( -- ) module m ;", "'MODULE' inside a definition; is a ';' missing?"),
        (": main ( -- ) public: ;", "PUBLIC: belongs inside a module"),
        ("module m : a ( -- ) ; : a ( -- ) ; end : main ( -- ) ;", "'m.a' is already defined"),
        ("module m 0 value a : a ( -- ) ; end : main ( -- ) ;", "'m.a' is already defined"),
        (": a ( -- ) ; module m public: a ; : a ( -- ) ; end : main ( -- ) ;", "'a' is already defined"),
        ("module m public: dup ; : dup ( -- ) ; end : main ( -- ) ;", "'dup' is a core word and cannot be defined again"),
        ("module m : a ( -- ) ; end bank 1 inline", "a word that runs with a page of its own stays a call; it cannot also say INLINE"),
        ("module m : a ( -- ) ; end inline noinline", "a word cannot be both INLINE and NOINLINE"),
        ("module m 0 value v end : main ( -- ) 1 to v ;", "'v' is not a value, so TO cannot store in it"),
        ("module m : f ( a b c d -- e ) + + + ; end noinline : main ( -- n ) 1 2 3 4 m.f ;", "'m.f' is NOINLINE and passes more than three values one way"),
    ],
)
def test_module_misused_is_rejected(source, message):
    assert message_for(source) == message, f"{source!r} should be refused with: {message}"
