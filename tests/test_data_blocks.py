import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.machines import SPECTRUM_128K
from zf80.parser import parse


def content_of(source, name="t"):
    return next(data.content for data in parse(source).data if data.name == name)


def message_for(source):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    return raised.value.message


@pytest.mark.parametrize(
    ("block", "created"),
    [
        ("bytes: t 1 2 3 ;", "create t 1 c, 2 c, 3 c,"),
        ("cells: t 1 2 3 ;", "create t 1 , 2 , 3 ,"),
        ("bytes: t $FF %101 'A' -1 ;", "create t $FF c, %101 c, 'A' c, -1 c,"),
        ("cells: t $1234 -2 'A' ;", "create t $1234 , -2 , 'A' ,"),
        ("bytes: t ;", "create t"),
        ("cells: t ;", "create t"),
        ('bytes: t 1 z" ab" 2 ;', 'create t 1 c, z" ab" 2 c,'),
        ("BYTES: t 7 ;", "create t 7 c,"),
        ("bytes: t\n  1 2   \\ a row\n  3 4 ;", "create t 1 c, 2 c, 3 c, 4 c,"),
        ("3 constant three bytes: t three three ;", "3 constant three create t three c, three c,"),
        ("3 constant three cells: t three 4 ;", "3 constant three create t three , 4 ,"),
    ],
)
def test_data_block_holds_what_create_would_with_a_comma_after_each_number(block, created):
    assert content_of(block) == content_of(created), (
        f"{block!r} should lay out the same data as {created!r}"
    )


@pytest.mark.parametrize(
    "source",
    [
        "bytes: t 1 2 ; 5 constant five : main ( -- n ) five ;",
        "cells: t 1 2 ; 5 value five : main ( -- n ) five ;",
        "bytes: t 1 2 ; bytes: u 3 ; : main ( -- n ) u c@ ;",
        "bytes: t 1 2 ; variable v : main ( -- n ) v @ ;",
    ],
)
def test_data_block_ends_at_its_semicolon(source):
    assert content_of(source) == bytes([1, 2]) or content_of(source) == bytes([1, 0, 2, 0]), (
        "what follows the ; of a block should not be read as more of it"
    )
    compile_source(source)


def test_data_block_takes_a_page_after_its_semicolon():
    source = "bytes: t 1 2 ; bank 1 : get ( -- n ) t c@ ; bank 1 : main ( -- n ) get ;"
    assert parse(source).data[0].bank == 1, "BANK after the ; of a block should place its data"
    compile_source(source, machine=SPECTRUM_128K)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("bytes: t 1 2", "'BYTES:' is not closed with ';'"),
        ("cells: t", "'CELLS:' is not closed with ';'"),
        ("bytes:", "BYTES: needs a name"),
        ("bytes: 5 ;", "a name cannot be a number"),
        ("bytes: t 1 dup ;", "expected a number or ';' in BYTES:, found 'dup'"),
        ("cells: t 1 , 2 , ;", "expected a number or ';' in CELLS:, found ','"),
        ("bytes: t 1 c, ;", "expected a number or ';' in BYTES:, found 'c,'"),
        ("bytes: t 256 ;", "256 does not fit in a byte"),
        ("bytes: t -129 ;", "-129 does not fit in a byte"),
        ("300 constant big bytes: t big ;", "big does not fit in a byte"),
        ("cells: t 70000 ;", "70000 does not fit in 16 bits"),
        ('cells: t z" ab" ;', "a string goes in BYTES:, not in CELLS:"),
        ("bytes: t 1 ; bytes: t 2 ; : main ( -- ) ;", "'t' is already defined"),
        ("bytes: dup 1 ; : main ( -- ) ;", "'dup' is a core word and cannot be defined again"),
        (": main ( -- ) bytes: ;", "BYTES: belongs outside a definition"),
        (": main ( -- ) cells: ;", "CELLS: belongs outside a definition"),
    ],
)
def test_data_block_misused_is_rejected(source, message):
    assert message_for(source) == message, f"{source!r} should be refused with: {message}"
