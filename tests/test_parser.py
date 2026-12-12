import re

import pytest

from zf80.errors import CompileError
from zf80.parser import parse
from zf80.syntax import (
    Is,
    Vector,
    Begin,
    Data,
    Definition,
    If,
    Number,
    Signature,
    Times,
    Walk,
    WordRef,
)


def only_definition(source):
    (definition,) = parse(source).definitions
    return definition


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        pytest.param("0", 0, id="zero"),
        pytest.param("200", 200, id="decimal"),
        pytest.param("65535", 0xFFFF, id="largest-cell"),
        pytest.param("-1", 0xFFFF, id="negative-wraps-to-a-cell"),
        pytest.param("-32768", 0x8000, id="most-negative"),
        pytest.param("#ff", 0xFF, id="hex-lower"),
        pytest.param("#BEEF", 0xBEEF, id="hex-upper"),
        pytest.param("#4000", 16384, id="hex-address"),
        pytest.param("#0", 0, id="hex-zero"),
        pytest.param("$ff", 0xFF, id="hex-with-a-dollar-lower"),
        pytest.param("$BEEF", 0xBEEF, id="hex-with-a-dollar-upper"),
        pytest.param("%1010", 0b1010, id="binary"),
        pytest.param("'A'", 65, id="character"),
        pytest.param("'''", 39, id="quote-character"),
    ],
)
def test_parse_reads_number_literals(literal, expected):
    definition = only_definition(f": w {literal} ;")

    assert definition.body == (Number(expected),), (
        f"parse should read {literal} as the cell {expected}"
    )


@pytest.mark.parametrize("word", ["#", "#G1", "#-1", "##FF", "#FFG", "#x"])
def test_parse_reads_a_word_that_is_not_all_hex_digits_as_a_word(word):
    definition = only_definition(f": w {word} ;")

    assert definition.body == (WordRef(word.lower()),), (
        f"{word} is no hex number and should stay a word"
    )


@pytest.mark.parametrize(
    ("source", "content"),
    [
        ("bytes: t #FF #10 ;", b"\xff\x10"),
        ("cells: t #4000 ;", b"\x00\x40"),
        ("create t #7F c, #5800 ,", b"\x7f\x00\x58"),
        ("#FE constant port bytes: t port ;", b"\xfe"),
    ],
)
def test_parse_reads_hex_with_a_hash_in_data(source, content):
    assert parse(source).data[0].content == content, f"{source!r} should lay out its hex numbers"


def test_parse_refuses_a_hex_number_too_large_for_a_cell():
    with pytest.raises(CompileError) as raised:
        parse(": w #10000 ;")

    assert raised.value.message == "#10000 does not fit in 16 bits", (
        "a hex number over #FFFF should be refused like any number too large"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            ": nothing ;",
            Definition("nothing", None, ()),
            id="empty-body",
        ),
        pytest.param(
            ": Double DUP + ;",
            Definition("double", None, (WordRef("dup"), WordRef("+"))),
            id="names-fold-to-lower-case",
        ),
        pytest.param(
            ": nip ( a b -- b ) swap drop ;",
            Definition(
                "nip",
                Signature(("a", "b"), ("b",)),
                (WordRef("swap"), WordRef("drop")),
            ),
            id="signature",
        ),
        pytest.param(
            ": main ( -- ) ;",
            Definition("main", Signature((), ()), ()),
            id="empty-signature",
        ),
        pytest.param(
            ": w 1 ( not a signature ) 2 ;",
            Definition("w", None, (Number(1), Number(2))),
            id="parentheses-in-a-body-are-comments",
        ),
        pytest.param(
            ": w ( -- n ) 0 3 times i + next ;",
            Definition(
                "w",
                Signature((), ("n",)),
                (
                    Number(0),
                    Number(3),
                    Times((WordRef("i"), WordRef("+"))),
                ),
            ),
            id="times-loop",
        ),
        pytest.param(
            ": w 2 times 3 times next next ;",
            Definition(
                "w",
                None,
                (Number(2), Times((Number(3), Times(())))),
            ),
            id="nested-times-loops",
        ),
    ],
)
def test_parse_builds_definitions(source, expected):
    assert only_definition(source) == expected, (
        "parse should turn a colon definition into a Definition tree"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("create buf 256 allot", (Data("buf", bytes(256)),), id="allot"),
        pytest.param("create Mark", (Data("mark", b""),), id="no-space"),
        pytest.param("create r 2 allot 3 allot", (Data("r", bytes(5)),), id="allot-twice"),
        pytest.param("create t 65 c, $1234 ,", (Data("t", b"A\x34\x12"),), id="bytes-and-cells"),
        pytest.param('create s z" two words" 1 allot', (Data("s", b"two words\0\0"),), id="zero-terminated-string"),
        pytest.param(
            "create a 1 allot : main ; create b $10 allot",
            (Data("a", bytes(1)), Data("b", bytes(16))),
            id="mixed-with-definitions",
        ),
        pytest.param("variable Count", (Data("count", bytes(2)),), id="variable-is-one-cell"),
        pytest.param(
            "6 constant size create buf size allot size c,",
            (Data("buf", bytes(6) + b"\x06"),),
            id="constant-as-a-size-and-a-value",
        ),
    ],
)
def test_parse_reads_data_declarations(source, expected):
    assert parse(source).data == expected, (
        "CREATE name with optional n ALLOT should declare zero-filled data"
    )


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("if 1 then", If((Number(1),), ()), id="if-then"),
        pytest.param("if 1 else 2 then", If((Number(1),), (Number(2),)), id="if-else-then"),
        pytest.param("if else then", If((), ()), id="empty-branches"),
        pytest.param(
            "if if 1 then else 2 then",
            If((If((Number(1),), ()),), (Number(2),)),
            id="nested",
        ),
    ],
)
def test_parse_reads_conditionals(body, expected):
    assert only_definition(f": w {body} ;").body == (expected,), (
        "IF … ELSE … THEN should parse into an If node with both bodies"
    )


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("begin 1 until", Begin((Number(1),), "until"), id="until"),
        pytest.param("begin 1 again", Begin((Number(1),), "again"), id="again"),
        pytest.param(
            "begin 1 while 2 repeat",
            Begin((Number(1),), "while", (Number(2),)),
            id="while-repeat",
        ),
    ],
)
def test_parse_reads_begin_loops(body, expected):
    assert only_definition(f": w {body} ;").body == (expected,), (
        "BEGIN loops should parse into a Begin node naming how they end"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("256 constant Size", Definition("size", Signature((), ("size",)), (Number(256),)), id="decimal"),
        pytest.param("$ff constant mask", Definition("mask", Signature((), ("mask",)), (Number(255),)), id="hex"),
        pytest.param("-1 constant true", Definition("true", Signature((), ("true",)), (Number(0xFFFF),)), id="negative"),
    ],
)
def test_parse_reads_a_constant_as_a_word_that_leaves_its_value(source, expected):
    assert only_definition(source) == expected, (
        "n CONSTANT name should define a word with no inputs that leaves n"
    )


def test_parse_reads_walk_loops():
    definition = only_definition(": w 3 walk c@ next ;")

    assert definition.body == (Number(3), Walk((WordRef("c@"),))), (
        "WALK … NEXT should parse into a Walk node holding its body"
    )


def test_parse_keeps_definitions_in_source_order():
    program = parse(": a ;\n: b ;\n: c ;")

    assert [d.name for d in program.definitions] == ["a", "b", "c"], (
        "parse should keep definitions in the order they are written"
    )


@pytest.mark.parametrize(
    ("source", "message", "position"),
    [
        pytest.param("dup", "expected ':'", (1, 1), id="stray-top-level-word"),
        pytest.param(": w 1", "not closed with ';'", (1, 1), id="missing-semicolon"),
        pytest.param(":", "needs a name", (1, 1), id="missing-name"),
        pytest.param(": 12 ;", "cannot be a number", (1, 3), id="numeric-name"),
        pytest.param("create", "CREATE needs a name", (1, 1), id="create-without-name"),
        pytest.param("create 5", "cannot be a number", (1, 8), id="numeric-data-name"),
        pytest.param("create b 4 +", "expected ALLOT", (1, 12), id="size-without-allot"),
        pytest.param("5 dup", "expected CONSTANT", (1, 3), id="number-without-constant"),
        pytest.param("5", "expected CONSTANT", (1, 1), id="number-alone"),
        pytest.param("5 constant", "CONSTANT needs a name", (1, 3), id="constant-without-name"),
        pytest.param("5 constant 6", "cannot be a number", (1, 12), id="numeric-constant-name"),
        pytest.param("variable", "VARIABLE needs a name", (1, 1), id="variable-without-name"),
        pytest.param(": constant ;", "cannot be used as a name", (1, 3), id="constant-is-reserved"),
        pytest.param(": w begin 1 ;", "'BEGIN' is not closed", (1, 5), id="open-begin"),
        pytest.param(": w 1 until ;", "'UNTIL' without a matching 'BEGIN'", (1, 7), id="stray-until"),
        pytest.param(": w 3 walk ;", "'WALK' is not closed", (1, 7), id="open-walk"),
        pytest.param(": w if 1 ;", "'IF' is not closed with 'THEN'", (1, 5), id="open-if"),
        pytest.param(": w then ;", "'THEN' without a matching 'IF'", (1, 5), id="stray-then"),
        pytest.param(": w 1 else ;", "'ELSE' without a matching 'IF'", (1, 7), id="stray-else"),
        pytest.param(": ; ;", "cannot be used as a name", (1, 3), id="reserved-name"),
        pytest.param(
            ": a 1\n: b ;",
            "definition of 'a' is not closed with ';'",
            (1, 1),
            id="definition-left-open-before-another",
        ),
        pytest.param(
            ": w 1 if : b ; then ;",
            "':' inside IF or a loop",
            (1, 10),
            id="definition-inside-if",
        ),
        pytest.param(": w next ;", "without a matching 'TIMES'", (1, 5), id="stray-next"),
        pytest.param(": w 3 times ;", "not closed with 'NEXT'", (1, 7), id="open-times"),
        pytest.param(": w ( a b ) ;", "needs '--'", (1, 5), id="signature-without-dashes"),
        pytest.param(": w ( a -- b", "not closed with ')'", (1, 5), id="open-signature"),
        pytest.param(": w 1 ( oops ;", "not closed with ')'", (1, 7), id="open-comment"),
        pytest.param(": w 70000 ;", "does not fit in 16 bits", (1, 5), id="number-too-large"),
        pytest.param(": w -40000 ;", "does not fit in 16 bits", (1, 5), id="number-too-small"),
    ],
)
def test_parse_reports_errors_with_their_position(source, message, position):
    with pytest.raises(CompileError, match=re.escape(message)) as raised:
        parse(source)

    assert (raised.value.line, raised.value.column) == position, (
        "CompileError should point at the token that caused it"
    )


def test_compile_error_text_starts_with_the_position():
    with pytest.raises(CompileError) as raised:
        parse("\n  dup")

    assert str(raised.value).startswith("2:3: "), (
        "CompileError should print as line:column: message"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("vector tick ( -- )", (Vector("tick", Signature((), ())),), id="no-values"),
        pytest.param(
            "vector Op ( a b -- c )",
            (Vector("op", Signature(("a", "b"), ("c",))),),
            id="with-values",
        ),
    ],
)
def test_parse_reads_vector_declarations(source, expected):
    assert parse(source).vectors == expected, (
        "VECTOR name ( inputs -- outputs ) should declare a retargetable word"
    )


def test_parse_reads_is_with_the_word_before_it_and_the_vector_after():
    definition = only_definition(": w play is tick 1 ;")

    assert definition.body == (Is("play", "tick"), Number(1)), (
        "word IS vector should parse into one node naming both, not a call of word"
    )


@pytest.mark.parametrize(
    ("source", "message", "position"),
    [
        pytest.param("vector", "VECTOR needs a name", (1, 1), id="vector-without-name"),
        pytest.param("vector tick", "VECTOR needs a signature", (1, 8), id="vector-without-signature"),
        pytest.param("vector tick : main ;", "VECTOR needs a signature", (1, 8), id="vector-then-definition"),
        pytest.param(": w is tick ;", "IS needs a word before it", (1, 5), id="is-first"),
        pytest.param(": w play is ;", "IS needs the name of a vector after it", (1, 10), id="is-last"),
        pytest.param(": w 5 is tick ;", "IS needs a word before it", (1, 7), id="is-after-a-number"),
        pytest.param(": is ;", "cannot be used as a name", (1, 3), id="is-is-reserved"),
    ],
)
def test_parse_reports_vector_errors_with_their_position(source, message, position):
    with pytest.raises(CompileError, match=re.escape(message)) as raised:
        parse(source)

    assert (raised.value.line, raised.value.column) == position, (
        "CompileError should point at the token that caused it"
    )
