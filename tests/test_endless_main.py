import pytest

from zf80.cli import main
from zf80.compiler import compile_source
from zf80.harness import TickBudgetExceeded, run_for, run_image

STRIPES = ": main ( -- ) begin 1 $fe p! 2 $fe p! again ;"
COUNTS = "variable passes : main ( -- ) begin passes @ 1+ passes ! again ;"
RETURNS = ": main ( -- n ) 0 9 times i + next ;"
ECHO = ": main ( -- ) begin $fefe p@ $fe p! again ;"
A_FRAME = 69_888


def running(source, ticks, **options):
    assembly = compile_source(source)
    return assembly, run_for(assembly.image, assembly.org, ticks, **options)


def test_main_may_loop_for_ever_and_leave_nothing():
    assembly = compile_source(STRIPES)

    assert [name for name in assembly.symbols if name.startswith("slot:main.r")] == [], (
        "a main that never ends has no results to store"
    )


def test_run_until_return_gives_up_on_a_main_that_never_ends():
    assembly = compile_source(STRIPES)

    with pytest.raises(TickBudgetExceeded):
        run_image(assembly.image, assembly.org, tick_budget=10_000)


def test_run_for_stops_an_endless_main_after_the_t_states_asked_for():
    _, run = running(STRIPES, A_FRAME)

    assert A_FRAME <= run.ticks < A_FRAME + 30, (
        "run_for should stop with the instruction that reaches the T-states asked for"
    )


def test_run_for_hands_back_the_port_writes_made_so_far_in_order():
    _, run = running(STRIPES, A_FRAME)
    values = [write.value for write in run.port_writes]

    assert (values[:4], set(values), len(values) > 500) == ([1, 2, 1, 2], {1, 2}, True), (
        "the border writes of a frame's worth of running should alternate "
        "from the first pass on"
    )


def test_port_writes_carry_the_t_state_they_were_made_at():
    _, run = running(STRIPES, 5_000)
    times = [write.tick for write in run.port_writes]
    gaps = [later - earlier for earlier, later in zip(times, times[1:])]

    assert (times == sorted(times), gaps[2:8], gaps[0] > 0) == (
        True,
        gaps[0:2] * 3,
        True,
    ), (
        "each write should be stamped with when it happened, so a loop of "
        "two writes shows the same two gaps over and over"
    )


def test_run_for_hands_back_memory_as_it_stands():
    assembly, short = running(COUNTS, 10_000)
    _, long = running(COUNTS, 20_000)
    at = assembly.symbols["data:passes"]

    assert 0 < short.word(at) < long.word(at) <= 2 * short.word(at) + 1, (
        "the counter in memory should show the passes made so far, about "
        "twice as many after twice the time"
    )


def test_run_for_stops_early_when_the_program_returns():
    assembly = compile_source(RETURNS)
    whole = run_image(assembly.image, assembly.org)
    stopped = run_for(assembly.image, assembly.org, 1_000_000)

    assert (stopped.ticks, stopped.word(assembly.symbols["slot:main.r0"])) == (whole.ticks, 36), (
        "a program that returns before its time is up should end there"
    )


def test_run_for_answers_port_reads():
    _, run = running(ECHO, 2_000, port_input=lambda port: port >> 8)

    assert {write.value for write in run.port_writes} == {0xFE}, (
        "what the port answers should be what the endless loop writes back"
    )


@pytest.fixture
def endless_file(tmp_path):
    path = tmp_path / "stripes.zf"
    path.write_text(STRIPES)
    return path


def test_cli_writes_a_snapshot_of_a_program_that_never_ends(endless_file):
    status = main([str(endless_file)])

    assert (status, endless_file.with_suffix(".z80").exists()) == (0, True), (
        "a main that loops for ever should compile to a snapshot like any other"
    )


@pytest.mark.parametrize(
    "options",
    [pytest.param(["--profile"], id="profile"), pytest.param(["--tune", "counts.json"], id="tune")],
)
def test_cli_says_why_it_cannot_measure_a_program_that_never_ends(endless_file, capsys, options, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    status = main([str(endless_file), *options])

    assert (status, "did not return" in capsys.readouterr().err) == (1, True), (
        "measuring needs the program to return, and the message should say so"
    )
