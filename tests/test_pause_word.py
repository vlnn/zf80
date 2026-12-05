import pytest

from zf80.compiler import compile_source
from zf80.errors import CompileError
from zf80.harness import run_for, run_image
from zf80.levels import LEVELS
from zf80.machines import SPECTRUM_48K, SPECTRUM_128K

BORDER = 0xFE
STRIPES = """
8 constant bands
38 constant band-height

: border ( colour -- )    $FE p! ;
: band ( colour -- )      border  band-height lines pause ;
: stripes ( -- )          sync  bands times  i band  next ;

: main ( -- )             begin  stripes  again ;
"""


def between_writes(source, machine=SPECTRUM_48K, level="2"):
    assembly = compile_source(source, machine=machine, level=LEVELS[level])
    first, second = run_image(assembly.image, assembly.org, machine=machine).port_writes
    return second.tick - first.tick


def two_writes(pause):
    return f": main 1 $fe p! {pause} 2 $fe p! ;"


@pytest.mark.parametrize("level", sorted(LEVELS))
@pytest.mark.parametrize("ticks", [4, 8, 10, 21, 28, 29, 100, 101, 1000, 8512, 65_535])
def test_pause_adds_exactly_its_t_states_between_two_port_writes(ticks, level):
    with_pause = between_writes(two_writes(f"{ticks} pause"), level=level)

    assert with_pause - between_writes(two_writes(""), level=level) == ticks, (
        f"{ticks} PAUSE should put exactly {ticks} T-states between the "
        "writes, with no saving of registers around it"
    )


@pytest.mark.parametrize(
    ("machine", "expected"),
    [pytest.param(SPECTRUM_48K, 38 * 224, id="48k"), pytest.param(SPECTRUM_128K, 38 * 228, id="128k")],
)
def test_pause_takes_a_count_worked_out_when_compiling(machine, expected):
    with_pause = between_writes(two_writes("38 lines pause"), machine)

    assert with_pause - between_writes(two_writes(""), machine) == expected, (
        "38 LINES PAUSE should last 38 scan lines of the machine built for"
    )


def test_values_in_registers_stay_there_across_a_pause():
    source = "create b 7 , : main ( -- n ) b @ dup 3 * {} swap b @ + + ;"
    runs = []
    for pause in ("", "500 pause"):
        assembly = compile_source(source.format(pause))
        run = run_image(assembly.image, assembly.org)
        runs.append((run.word(assembly.symbols["slot:main.r0"]), run.ticks, len(assembly.image)))
    (plain, plain_ticks, _), (paused, paused_ticks, _) = runs

    assert (plain, paused, paused_ticks - plain_ticks) == (35, 35, 500), (
        "a pause should cost its T-states and nothing more: the values "
        "around it are neither pushed nor moved"
    )


def test_pause_of_nothing_is_no_code():
    sizes = [len(compile_source(two_writes(p)).image) for p in ("", "0 pause")]

    assert sizes[0] == sizes[1], "0 PAUSE should compile to nothing"


@pytest.mark.parametrize(
    ("source", "message"),
    [
        pytest.param(
            "create b 100 , : main b @ pause ;",
            "PAUSE needs a number of T-states that is known when compiling",
            id="count-read-at-run-time",
        ),
        pytest.param(
            ": main 5 pause ;",
            "PAUSE cannot take exactly 5 T-states; it can take 4, any even "
            "number from 8, 21, 25, and anything from 28",
            id="count-no-instructions-add-up-to",
        ),
        pytest.param(
            ": main 27 pause ;",
            "PAUSE cannot take exactly 27 T-states; it can take 4, any even "
            "number from 8, 21, 25, and anything from 28",
            id="twenty-seven",
        ),
    ],
)
def test_pause_is_rejected_when_it_cannot_be_exact(source, message):
    with pytest.raises(CompileError) as raised:
        compile_source(source)

    assert raised.value.message == message, "the compiler should say why the pause cannot be made"


def test_pause_in_a_word_takes_the_count_its_caller_gives():
    source = ": wait ( t -- ) pause ; : main 1 $fe p! 300 wait 2 $fe p! ;"

    assert between_writes(source) - between_writes(two_writes("")) == 300, (
        "a constant passed to a word that pauses should be known once the "
        "word is written into its caller"
    )


@pytest.mark.parametrize("machine", [SPECTRUM_48K, SPECTRUM_128K], ids=lambda m: m.name)
def test_border_stripes_fall_on_the_same_lines_of_every_frame(machine):
    assembly = compile_source(STRIPES, machine=machine)
    frames = 4
    run = run_for(assembly.image, assembly.org, (frames + 1) * machine.frame_ticks, machine=machine)
    writes = run.port_writes[: 8 * frames]
    into_frame = [w.tick % machine.frame_ticks for w in writes]
    by_band = [into_frame[band::8] for band in range(8)]
    band = 38 * machine.line_ticks

    assert (
        [w.value for w in writes] == list(range(7, -1, -1)) * frames,
        all(max(times) - min(times) < 4 for times in by_band),
        all(band <= later[0] - earlier[0] < band + 120 for earlier, later in zip(by_band, by_band[1:])),
    ) == (True, True, True), (
        "each of the eight bands should start at the same point of every "
        "frame, give or take a halted processor's step, 38 lines and the "
        "loop's own time after the band before"
    )
