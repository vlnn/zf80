import pytest
from programs import PROGRAMS

from zf80.banking import MOST_PUT_BACK_TRIES, PagesFull, coldest_first, fitted, stack_room
from zf80.compiler import compile_source, measured_block_counts
from zf80.harness import run_image
from zf80.instructions import WINDOW, ImageTooLarge
from zf80.lower import lower
from zf80.machines import SCORPION, SPECTRUM_48K, SPECTRUM_128K
from zf80.parser import parse



def resident_end(assembly):
    """Where what is always in memory has to end for this program's stack."""
    return WINDOW - stack_room(assembly.stack_need)
BODY = "3 * 7 + dup 5 * xor " * 6
PAGED = [SPECTRUM_128K, SCORPION]


def words(*definitions, main):
    return " ".join(["variable seed", *definitions, f": main {main} ;"])


SETUP = f": setup ( n -- m ) {BODY} ;"
STEP = f": step ( n -- m ) {BODY} 1+ ;"
REPORT = f": report ( n -- m ) {BODY} 2 + ;"
RUN = "seed @ setup 100 times step next report"
HOT_AND_COLD = words(SETUP, STEP, REPORT, main=RUN)


def order(source):
    return coldest_first(lower(parse(source), SPECTRUM_128K))


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(HOT_AND_COLD, ("report", "setup", "step"), id="loop-body-is-hot"),
        pytest.param(
            words(
                f": inner ( n -- m ) {BODY} ;",
                f": outer ( n -- m ) {BODY} 10 times inner next ;",
                main="seed @ 5 times outer next",
            ),
            ("outer", "inner"),
            id="a-word-is-as-hot-as-its-callers-make-it",
        ),
        pytest.param(
            words(
                "vector shape ( n -- m )",
                f": drawn ( n -- m ) {BODY} ;",
                f": once ( n -- m ) {BODY} 1+ ;",
                main="drawn is shape seed @ 100 times shape next once",
            ),
            ("once", "drawn"),
            id="a-word-behind-a-vector-is-as-hot-as-the-vector",
        ),
        pytest.param(
            words(SETUP, ": tiny ( n -- m ) 3 + ;", main="seed @ setup tiny"),
            ("setup",),
            id="a-small-word-is-not-worth-a-page",
        ),
        pytest.param(
            words(SETUP, f"{REPORT} resident", main="seed @ setup report"),
            ("setup",),
            id="resident-keeps-a-word-where-it-is",
        ),
        pytest.param(
            words(SETUP, f"{REPORT} bank 1", main="seed @ setup report"),
            ("setup",),
            id="a-word-placed-by-hand-stays-there",
        ),
        pytest.param(
            words(SETUP, f": wide ( a b c d -- e ) + + + {BODY} ;", main="seed @ setup 2 3 4 wide"),
            ("setup",),
            id="a-word-passing-four-values-cannot-be-a-call",
        ),
        pytest.param(words(main=f"seed @ {BODY}"), (), id="main-never-moves"),
    ],
)
def test_coldest_first_lists_the_words_that_may_move_by_estimated_calls(source, expected):
    assert order(source) == expected, (
        "coldest_first should list movable words from the least to the most often called"
    )


class Built:
    def __init__(self, floating, size):
        self.floating = floating
        self.size = size


def build_freeing(freed, whole=1000, builds=None):
    """A build whose size shrinks by `freed` for each word moved; `freed` is
    one number for all words or a number for each."""

    def build(floating):
        if builds is not None:
            builds.append(floating)
        each = freed if isinstance(freed, dict) else dict.fromkeys(floating, freed)
        return Built(floating, whole - sum(each[word] for word in floating))

    return build


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        pytest.param(1000, (), id="fits-as-it-is"),
        pytest.param(999, ("a",), id="one-is-enough"),
        pytest.param(750, ("a", "b", "c"), id="three-needed"),
        pytest.param(500, ("a", "b", "c", "d", "e"), id="all-needed"),
    ],
)
def test_fitted_moves_as_few_of_the_coldest_words_as_makes_the_build_fit(limit, expected):
    result = fitted(("a", "b", "c", "d", "e"), build_freeing(100), lambda built: built.size <= limit)

    assert result.floating == expected, (
        "fitted should keep the shortest run of coldest words that brings the build under the limit"
    )


def test_fitted_puts_back_words_whose_move_was_not_needed():
    build = build_freeing({"a": 10, "b": 10, "c": 500})
    result = fitted(("a", "b", "c"), build, lambda built: built.size <= 600)

    assert result.floating == ("c",), (
        "once 'c' has to move, 'a' and 'b' free too little to matter and should stay"
    )


def test_fitted_tries_to_put_back_only_the_hottest_few():
    names = tuple(f"w{k}" for k in range(20))
    builds = []
    fitted(names, build_freeing(10, builds=builds), lambda built: built.size <= 800)
    put_back = {name for floating in builds if len(floating) == 19 for name in names if name not in floating}

    assert put_back == set(names[-MOST_PUT_BACK_TRIES:]), (
        "each try is a whole build, so only the hottest of the moved words "
        "should be tried without"
    )


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        pytest.param(ImageTooLarge, ("a", "b", "c"), id="too-large-to-assemble-means-move-more"),
        pytest.param(PagesFull, ("a",), id="full-pages-mean-move-fewer"),
    ],
)
def test_fitted_reads_a_failed_build_as_a_direction(failure, expected):
    def build(floating):
        if len(floating) == 2:
            raise failure("no room")
        return Built(floating, 1000 - 100 * len(floating))

    limit = 700 if failure is ImageTooLarge else 900
    result = fitted(("a", "b", "c"), build, lambda built: built.size <= limit)

    assert result.floating == expected, (
        "a build too large to assemble should make fitted move more words, "
        "and one whose pages are full move fewer"
    )


def test_fitted_builds_once_when_the_program_fits():
    builds = []
    fitted(("a", "b", "c"), build_freeing(100, builds=builds), lambda built: True)

    assert builds == [()], "a program that fits should be built once, with nothing moved"


def test_fitted_gives_up_when_moving_everything_is_not_enough():
    with pytest.raises(ValueError, match="below the paged window"):
        fitted(("a", "b"), build_freeing(100), lambda built: built.size <= 700)


def overflowing(source, machine, by):
    """The program built where all of it resident would be `by` bytes too long."""
    whole = compile_source(source)
    org = resident_end(whole) - len(whole.image) + by
    return compile_source(source, org=org, machine=machine)


def banked(assembly):
    return {
        label.removeprefix("word:")
        for label in assembly.pages
        if label.startswith("word:") and "." not in label
    }


def result(assembly, machine=SPECTRUM_128K):
    outcome = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    return outcome.word(assembly.symbols["slot:main.r0"])


@pytest.mark.parametrize("machine", PAGED, ids=lambda m: m.name)
def test_program_one_byte_too_long_gets_its_coldest_word_moved(machine):
    assembly = overflowing(HOT_AND_COLD, machine, by=1)

    assert (banked(assembly), assembly.moved) == ({"report"}, ("report",)), (
        "the coldest word should go to a page and the loop's word stay resident"
    )


@pytest.mark.parametrize("machine", PAGED, ids=lambda m: m.name)
@pytest.mark.parametrize("by", [1, 150, 300])
def test_program_with_words_moved_computes_what_it_did_before(machine, by):
    assembly = overflowing(HOT_AND_COLD, machine, by)
    whole = compile_source(HOT_AND_COLD)

    assert (
        result(assembly, machine),
        assembly.org + len(assembly.image) <= resident_end(assembly),
    ) == (run_image(whole.image, whole.org).word(whole.symbols["slot:main.r0"]), True), (
        "moving words to pages should leave the result alone and leave room "
        "for the stack below the window"
    )


def test_more_words_move_as_less_fits():
    moved = [len(overflowing(HOT_AND_COLD, SPECTRUM_128K, by).moved) for by in (1, 150, 300)]

    assert moved == [1, 2, 3], (
        "a longer overflow should move more words, coldest first"
    )


def test_resident_word_is_never_moved():
    source = words(SETUP, STEP, f"{REPORT} resident", main=RUN)
    assembly = overflowing(source, SPECTRUM_128K, by=1)

    assert assembly.moved == ("setup",), (
        "RESIDENT should keep 'report' in place, so the next coldest word moves"
    )


def test_program_that_cannot_fit_is_an_error_that_says_so():
    source = words(f"{SETUP} resident", main=f"seed @ setup {BODY}")

    with pytest.raises(ValueError, match="below the paged window"):
        overflowing(source, SPECTRUM_128K, by=1)


@pytest.mark.parametrize(("source", "expected"), PROGRAMS)
def test_program_that_fits_is_built_alike_for_a_machine_with_pages(source, expected):
    paged = compile_source(source, machine=SPECTRUM_128K)

    assert (paged.image, paged.banks, paged.moved) == (compile_source(source).image, {}, ()), (
        "nothing should move, and no code should change, while a program fits"
    )


def test_word_called_only_from_its_own_page_gets_no_entry_outside():
    source = words(
        ": helper ( n -- m ) dup 2 < if exit then 1- helper ; bank 1",
        ": outer ( n -- m ) helper 1+ ; bank 1",
        main="5 outer",
    )
    assembly = compile_source(source, machine=SPECTRUM_128K)

    assert ("far:outer" in assembly.symbols, "far:helper" in assembly.symbols) == (True, False), (
        "only a word reached from outside its page needs an entry in resident memory"
    )


def test_program_whose_banked_words_are_all_reached_from_outside_keeps_working():
    source = words(
        ": helper ( n -- m ) dup 2 < if exit then 1- helper ; bank 1",
        ": outer ( n -- m ) helper 1+ ; bank 1",
        main="5 outer",
    )

    assert result(compile_source(source, machine=SPECTRUM_128K)) == 2, (
        "5 outer counts down to 1 inside the page and adds 1"
    )


MISJUDGED = " ".join(
    [
        "create passes 200 ,",
        "variable seed",
        f": often ( n -- m ) {BODY} ;",
        f": seldom ( n -- m ) {BODY} 1+ ;",
        ": main seed @ passes @ times often next 20 times seldom next ;",
    ]
)


def org_overflowing(source, by):
    whole = compile_source(source)
    return resident_end(whole) - len(whole.image) + by


def test_loop_of_unknown_length_is_guessed_shorter_than_twenty_passes():
    assert order(MISJUDGED) == ("often", "seldom"), (
        "without measurements a loop whose count is not known weighs eight passes"
    )


def test_measured_calls_put_the_words_in_their_true_order():
    org = org_overflowing(MISJUDGED, by=1)
    measured = measured_block_counts(MISJUDGED, machine=SPECTRUM_128K, org=org)
    lowered = lower(parse(MISJUDGED), SPECTRUM_128K)

    assert (
        measured["word:often"],
        measured["word:seldom"],
        coldest_first(lowered, measured),
    ) == (200, 20, ("seldom", "often")), (
        "measuring a program that does not fit should count the calls of "
        "every word that may move, and those counts should order the words"
    )


@pytest.mark.parametrize(
    ("with_counts", "expected"),
    [
        pytest.param(False, ("often",), id="estimated"),
        pytest.param(True, ("seldom",), id="measured"),
    ],
)
def test_tuned_build_moves_the_word_that_was_measured_coldest(with_counts, expected):
    org = org_overflowing(MISJUDGED, by=1)
    measured = measured_block_counts(MISJUDGED, machine=SPECTRUM_128K, org=org) if with_counts else None
    assembly = compile_source(MISJUDGED, org=org, machine=SPECTRUM_128K, measured=measured)

    assert assembly.moved == expected, (
        "with measured counts the word that really ran least should move, "
        "not the one the loop estimate takes for coldest"
    )


def test_measured_build_runs_faster_than_the_estimated_one_here():
    org = org_overflowing(MISJUDGED, by=1)
    measured = measured_block_counts(MISJUDGED, machine=SPECTRUM_128K, org=org)
    ticks = [
        run_image(a.image, a.org, machine=SPECTRUM_128K, banks=a.banks).ticks
        for a in (
            compile_source(MISJUDGED, org=org, machine=SPECTRUM_128K),
            compile_source(MISJUDGED, org=org, machine=SPECTRUM_128K, measured=measured),
        )
    ]

    assert ticks[1] < ticks[0], (
        "moving the word called 20 times should cost less than moving the one called 200 times"
    )


@pytest.mark.parametrize("machine", [SPECTRUM_48K, SPECTRUM_128K], ids=lambda m: m.name)
def test_program_that_fits_is_measured_without_counting_calls(machine):
    measured = measured_block_counts(MISJUDGED, machine=machine)

    assert [key for key in measured if key.startswith("word:")] == [], (
        "calls per word are only needed to decide what moves, so a program "
        "that fits should record block counts alone"
    )
