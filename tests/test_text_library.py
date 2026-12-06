import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_image
from zf80.levels import DEFAULT, LEVELS

ALL_LEVELS = [pytest.param(level, id=f"O{level.name}") for level in LEVELS.values()]
PIXELS, COLOURS, COLUMNS, ROWS = 0x4000, 0x5800, 32, 24
ROM_COLOURS = 0x38

# A font in which every row of a character is the character's own code, so
# the screen can be read back as text.
FONT = "bytes: codes " + " ".join(str(code) for code in range(128) for _ in range(8)) + " ;\n"
SETUP = "include text.zf\n" + FONT + ": readable ( -- ) codes to text.font ;\n"


def screen_after(body, level=DEFAULT):
    assembly = compile_source(f"{SETUP}: main ( -- ) readable {body} ;", level=level)
    return run_image(assembly.image, assembly.org).memory


def cell(memory, row, col):
    return PIXELS + ((row & 0x18) << 8) + ((row & 7) << 5) + col


def text_at(memory, row, col, length):
    return "".join(chr(memory[cell(memory, row, col + k)] or 32) for k in range(length))


def colour_at(memory, row, col):
    return memory[COLOURS + row * COLUMNS + col]


def left_by_main(body, results):
    source = f"{SETUP}: main ( -- {' '.join('r' * results)} ) readable {body} ;"
    assembly = compile_source(source)
    run = run_image(assembly.image, assembly.org)
    return tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(results))


@pytest.mark.parametrize(
    ("body", "row", "col", "shown", "why"),
    [
        ("'A' emit", 0, 0, "A", "EMIT should draw at the top left when nothing was said"),
        ("5 7 at 'Z' emit", 5, 7, "Z", "AT should take the row, then the column"),
        ("2 3 at 'H' emit 'I' emit", 2, 3, "HI", "EMIT should move on by one column"),
        ('9 0 at z" HELLO" type', 9, 0, "HELLO", "TYPE should print to the zero that ends a string"),
        ("3 30 at 'A' emit 'B' emit 'C' emit", 4, 0, "C", "a row that is full should go on at the start of the next"),
        ("23 31 at 'A' emit 'B' emit", 0, 0, "B", "the screen that is full should go on at the top"),
        ("4 9 at 'A' emit cr 'B' emit", 5, 0, "B", "CR should go to the start of the next row"),
        ("23 5 at cr 'T' emit", 0, 0, "T", "CR on the last row should go to the top"),
        ("1 0 at 'A' emit space 'B' emit", 1, 0, "A B", "SPACE should print one space"),
        ("1 0 at 'A' emit 3 spaces 'B' emit", 1, 0, "A   B", "SPACES should print that many"),
        ("6 0 at 1234 u. 'X' emit", 6, 0, "1234 X", "U. should print a number and one space"),
        ("6 0 at 0 u. 'X' emit", 6, 0, "0 X", "U. should print 0 as one digit"),
        ("6 0 at 65535 u. 'X' emit", 6, 0, "65535 X", "U. should print the largest cell"),
        ("6 0 at 42 . 'X' emit", 6, 0, "42 X", ". should print a number that is not negative as U. does"),
        ("6 0 at -42 . 'X' emit", 6, 0, "-42 X", ". should print a minus before a negative number"),
        ("6 0 at -32768 . 'X' emit", 6, 0, "-32768 X", ". should print the most negative cell"),
        ('7 2 at ." READY" \'!\' emit', 7, 2, "READY!", '." should print its text where the cursor is'),
    ],
)
@pytest.mark.parametrize("level", ALL_LEVELS)
def test_text_prints_at_the_cursor_and_moves_it(body, row, col, shown, why, level):
    assert text_at(screen_after(body, level), row, col, len(shown)) == shown, why


@pytest.mark.parametrize(
    ("body", "colour", "why"),
    [
        ("'A' emit", ROM_COLOURS, "a program that says nothing prints black on white, as the ROM leaves the screen"),
        ("2 text.ink 'A' emit", 0x3A, "INK should change the ink alone"),
        ("1 text.paper 'A' emit", 0x08, "PAPER should change the paper alone"),
        ("6 text.paper 1 text.ink 'A' emit", 0x31, "PAPER and INK should make one colour"),
        ("#47 to text.attr 'A' emit", 0x47, "the whole colour byte should be settable, bright and flash included"),
        ("#47 to text.attr 2 text.ink 'A' emit", 0x42, "INK should keep bright and flash"),
    ],
)
def test_text_colours_the_cell_it_prints_in(body, colour, why):
    assert colour_at(screen_after(f"0 0 at {body}"), 0, 0) == colour, why


def test_text_leaves_the_colour_of_other_cells_alone():
    memory = screen_after("3 3 at 2 text.ink 'A' emit")
    assert (colour_at(memory, 3, 2), colour_at(memory, 3, 4)) == (0, 0), (
        "printing one character should colour one cell"
    )


def test_cls_wipes_the_pixels_colours_every_cell_and_goes_home():
    memory = screen_after("5 5 at 'A' emit  1 text.paper 7 text.ink cls  'B' emit")
    assert text_at(memory, 5, 5, 1) == " ", "CLS should wipe what was printed"
    assert set(memory[COLOURS : COLOURS + COLUMNS * ROWS]) == {0x0F}, (
        "CLS should give every cell the colours that are set"
    )
    assert text_at(memory, 0, 0, 1) == "B", "CLS should put the cursor at the top left"


def test_text_prints_on_another_screen_when_told_where_it_is():
    memory = screen_after("#C000 to text.base  2 4 at 'A' emit")
    elsewhere = 0xC000 + cell(memory, 2, 4) - PIXELS
    assert (memory[elsewhere], memory[0xD800 + 2 * COLUMNS + 4], memory[cell(memory, 2, 4)]) == (
        ord("A"),
        ROM_COLOURS,
        0,
    ), "with TEXT.BASE at #C000 the pixels and the colour should go there and not to #4000"


def test_text_says_where_the_cursor_is():
    assert left_by_main("7 30 at 'A' emit 'B' emit 'C' emit text.row text.col", 2) == (8, 1), (
        "TEXT.ROW and TEXT.COL should be where the next character goes"
    )


def test_text_reads_the_rom_font_when_no_other_is_given():
    assembly = compile_source("include text.zf : main ( -- addr ) text.font ;")
    run = run_image(assembly.image, assembly.org)
    assert run.word(assembly.symbols["slot:main.r0"]) == 0x3C00, (
        "character c of the ROM is eight bytes at #3C00 + 8 c"
    )


def test_dot_quote_uses_a_type_of_the_program_when_it_has_one():
    source = (
        "variable seen : type ( addr -- ) c@ seen ! ; "
        ': main ( -- c ) ." HI" seen @ ;'
    )
    assembly = compile_source(source)
    run = run_image(assembly.image, assembly.org)
    assert run.word(assembly.symbols["slot:main.r0"]) == ord("H"), (
        '." should hand its text to the word TYPE, whoever defines it'
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (': main ( -- ) ." HI" ;', "'.\"' needs a word TYPE to print with; INCLUDE text.zf has one"),
        ('create t ." HI"', "expected ':' to start a definition, found '.\" HI\"'"),
        ('bytes: t ." HI" ;', "expected a number or ';' in BYTES:, found '.\" HI\"'"),
        (': main ( -- ) ." HI ;', "unknown word '.\"'"),
    ],
)
def test_dot_quote_misused_is_rejected(source, message):
    with pytest.raises(CompileError) as raised:
        compile_source(source)
    assert raised.value.message == message, f"{source!r} should be refused with: {message}"


def test_text_leaves_ink_and_paper_to_the_program():
    source = "include text.zf 5 value ink 3 value paper : main ( -- a b ) ink paper ;"
    assembly = compile_source(source)
    run = run_image(assembly.image, assembly.org)
    left = tuple(run.word(assembly.symbols[f"slot:main.r{k}"]) for k in range(2))
    assert left == (5, 3), (
        "INK and PAPER are names games use for their own things, so the library's are text.ink and text.paper"
    )
