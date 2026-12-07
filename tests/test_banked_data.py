import pytest

from zf80.banking import stack_room
from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.instructions import WINDOW
from zf80.lower import lower
from zf80.machines import MACHINES, SCORPION, SPECTRUM_48K, SPECTRUM_128K
from zf80.parser import parse

PAGED = [SPECTRUM_128K, SCORPION]
TABLE = "create table 10 c, 20 c, 30 c, bank 1 "
THIRD = TABLE + ": third ( -- b ) table 2 + c@ ; bank 1 : main third ;"
COUNTER = (
    "variable score bank 3 "
    ": bump ( n -- m ) score @ + dup score ! ; bank 3 "
    ": main 5 bump drop 7 bump ;"
)
TWO_PAGES = (
    "create left 11 , bank 1 "
    "create right 22 , bank 3 "
    ": from-left ( -- n ) left @ ; bank 1 "
    ": from-right ( -- n ) right @ ; bank 3 "
    ": main from-left from-right 100 * + ;"
)
MIXED = (
    "create near 5 , "
    "create far 7 , bank 1 "
    ": both ( -- n ) near @ far @ * ; bank 1 "
    ": main both ;"
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("create table 1 c, 2 c, bank 1 : main 1 ;", {"table": 1}, id="create"),
        pytest.param("variable score bank 3 : main 1 ;", {"score": 3}, id="variable"),
        pytest.param('create text z" hi" bank 4 : main 1 ;', {"text": 4}, id="string"),
        pytest.param(
            "create a 1 c, create b 2 c, bank 6 variable c : main 1 ;",
            {"a": None, "b": 6, "c": None},
            id="only-the-data-it-follows",
        ),
    ],
)
def test_bank_after_data_names_its_page(source, expected):
    assert {data.name: data.bank for data in parse(source).data} == expected, (
        "BANK n after CREATE's contents or after VARIABLE should place that data in page n"
    )


@pytest.mark.parametrize(
    ("machine", "source", "message"),
    [
        pytest.param(
            "128k",
            "create table 1 c, bank : main 1 ;",
            "BANK needs a page number",
            id="no-page-number",
        ),
        pytest.param(
            "48k",
            THIRD,
            "'table' is placed in RAM page 1, but the 48k has no paged memory",
            id="machine-without-pages",
        ),
        pytest.param(
            "128k",
            "create table 1 c, bank 5 : main 1 ;",
            "the 128k has no RAM page 5 for data; it has 0, 1, 3, 4, 6, 7",
            id="page-that-is-always-in-memory",
        ),
        pytest.param(
            "128k",
            TABLE + ": main table c@ ;",
            "'table' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it",
            id="used-from-resident-memory",
        ),
        pytest.param(
            "128k",
            TABLE + ": third ( -- b ) table c@ ; bank 3 : main third ;",
            "'table' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it",
            id="used-from-another-page",
        ),
        pytest.param(
            "128k",
            TABLE + ": third ( -- b ) table c@ ; : main third ;",
            "'table' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it",
            id="used-from-a-word-with-no-page",
        ),
    ],
)
def test_banked_data_is_rejected_where_it_cannot_work(machine, source, message):
    with pytest.raises(CompileError) as raised:
        compile_source(source, machine=MACHINES[machine])

    assert raised.value.message == message, "the compiler should say why the data cannot be used"


def ran(source, machine=SPECTRUM_128K):
    assembly = compile_source(source, machine=machine)
    outcome = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    return assembly, outcome


@pytest.mark.parametrize("machine", PAGED, ids=lambda m: m.name)
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(THIRD, 30, id="bytes-read-in-their-page"),
        pytest.param(COUNTER, 12, id="variable-written-in-its-page"),
        pytest.param(TWO_PAGES, 2211, id="data-in-two-pages"),
        pytest.param(MIXED, 35, id="resident-and-banked-data-in-one-word"),
    ],
)
def test_word_in_a_page_uses_the_data_in_that_page(source, expected, machine):
    assembly, outcome = ran(source, machine)

    assert outcome.word(assembly.symbols["slot:main.r0"]) == expected, (
        "a word placed in a page should read and write the data placed there"
    )


def test_banked_data_is_stored_in_its_page_and_not_in_resident_memory():
    assembly, _ = ran(THIRD)
    content = bytes([10, 20, 30])
    at = assembly.symbols["data:table"] - WINDOW

    assert (
        assembly.pages["data:table"],
        assembly.banks[1][at : at + 3],
        content in assembly.image,
    ) == (1, content, False), (
        "the table should be assembled into page 1, at its address in the window, and nowhere else"
    )


def test_variable_in_a_page_keeps_its_value_there():
    assembly, outcome = ran(COUNTER)
    at = assembly.symbols["data:score"] - WINDOW

    assert int.from_bytes(outcome.pages[3][at : at + 2], "little") == 12, (
        "after the run, page 3 should hold the variable's last value"
    )


def test_data_in_two_pages_may_share_an_address():
    assembly, _ = ran(TWO_PAGES)

    assert (assembly.pages["data:left"], assembly.pages["data:right"]) == (1, 3), (
        "each piece of data should be in the page it was given"
    )


def test_resident_data_stays_where_it_was():
    assembly, _ = ran(MIXED)

    assert ("data:near" in assembly.pages, assembly.symbols["data:near"] < WINDOW) == (False, True), (
        "data without BANK should stay in memory that is always there"
    )


def test_data_that_overfills_its_page_is_an_error():
    source = "create big 17000 allot bank 1 : first ( -- b ) big c@ ; bank 1 : main first ;"

    with pytest.raises(ValueError, match="RAM page 1 is given 170.. bytes"):
        compile_source(source, machine=SPECTRUM_128K)


def test_moved_word_goes_past_a_page_that_data_has_filled():
    body = "3 * 7 + dup 5 * xor " * 6
    source = (
        "variable seed "
        "create big 16300 allot bank 0 "
        ": first ( -- b ) big c@ ; bank 0 "
        f": setup ( n -- m ) {body} ; "
        f": step ( n -- m ) {body} 1+ ; "
        ": main seed @ setup 100 times step next first + ;"
    )
    whole = compile_source(source, machine=SPECTRUM_128K)
    org = WINDOW - stack_room(whole.stack_need) - len(whole.image) + 1
    assembly = compile_source(source, org=org, machine=SPECTRUM_128K)

    assert (assembly.moved, assembly.pages["word:setup"]) == (("setup",), 4), (
        "page 0 has no room left beside the data, so the moved word should "
        "go to page 4, the next one that runs at full speed"
    )


def test_unused_banked_data_takes_no_room():
    assembly = compile_source(TABLE + ": main 1 ;", machine=SPECTRUM_128K)

    assert assembly.banks == {}, "data that no reachable word mentions should not be assembled"


def test_48k_program_with_plain_data_is_unchanged():
    source = "create table 10 c, 20 c, : main table 1+ c@ ;"
    assembly = compile_source(source, machine=SPECTRUM_48K)

    assert (assembly.pages, run_image(assembly.image, assembly.org).word(assembly.symbols["slot:main.r0"])) == (
        {},
        20,
    ), "data without BANK should work as before"


def test_lowered_module_records_the_page_of_data_in_use():
    module = lower(parse(THIRD), SPECTRUM_128K)

    assert module.data_pages == {"table": 1}, "the module should carry each banked datum's page"
