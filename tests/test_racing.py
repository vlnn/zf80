import json
from dataclasses import replace

import pytest

from zf80 import cli
from zf80.cli import main
from zf80.compiler import compile_source, measured_block_counts
from zf80.harness import run_image
from zf80.levels import DEFAULT, FAST, SMALL
from zf80.machines import SPECTRUM_48K
from zf80.racing import RACED, SETTINGS, contenders, fastest, raced

ORG = 0x8000
CALLS_IN_A_LOOP = (
    "create t 64 allot "
    ": mix ( a b -- c ) a b + a xor b and a or b 3 * + a 5 * xor ; "
    ": main ( -- n ) 0 60 times i t + c@ mix i mix i 7 + mix next ;"
)


def ticks(source, level, measured=None):
    assembly = compile_source(source, level=level, measured=measured)
    return run_image(assembly.image, assembly.org).ticks


@pytest.mark.parametrize("level", [DEFAULT, FAST], ids=lambda level: f"O{level.name}")
def test_a_level_is_raced_as_it_is_first_and_then_with_each_setting_that_differs(level):
    tried = contenders(level)
    differing = [s for s in RACED if any(getattr(level, n) != v for n, v in s.items())]

    assert (tried[0], tried[1:]) == ({}, differing), (
        "the level's own settings should come first, so that they win a tie"
    )


def test_the_small_level_is_not_raced():
    assert contenders(SMALL) == [{}], "a level chosen for size should not be given up for speed"


@pytest.mark.parametrize(
    ("times", "expected"),
    [
        pytest.param([100, 90, 95], 1, id="the-fastest"),
        pytest.param([100, 100, 100], 0, id="the-first-of-a-tie"),
        pytest.param([100, None, 80], 2, id="one-that-did-not-build-is-out"),
        pytest.param([100, 100, 90, 90], 2, id="the-first-of-the-fastest"),
    ],
)
def test_the_fastest_run_wins_and_a_tie_goes_to_the_earlier(times, expected):
    assert fastest(times) == expected, f"run {expected} should win"


def test_racing_keeps_settings_no_slower_than_the_level_s_own():
    settings, counts = raced(CALLS_IN_A_LOOP, DEFAULT, SPECTRUM_48K, ORG)
    own = ticks(CALLS_IN_A_LOOP, DEFAULT, measured_block_counts(CALLS_IN_A_LOOP))

    assert ticks(CALLS_IN_A_LOOP, replace(DEFAULT, **settings), counts) <= own, (
        "the settings that won the race should run the program at least as "
        "fast as the level as it is"
    )


@pytest.fixture
def program(tmp_path):
    path = tmp_path / "calls.zf"
    path.write_text(CALLS_IN_A_LOOP)
    return path


def test_cli_tuning_writes_the_settings_that_won_beside_the_counts(program, tmp_path, mocker):
    won = {"inline_limit": 8}
    mocker.patch("zf80.cli.raced", return_value=(won, {"block:main/entry": 1}))
    file = tmp_path / "calls.counts"

    main([str(program), "--tune", str(file)])

    assert json.loads(file.read_text()) == {"block:main/entry": 1, SETTINGS: won}, (
        "--tune FILE should record the settings the race chose with the counts"
    )


def test_cli_tuning_writes_no_settings_when_the_level_as_it_is_won(program, tmp_path, mocker):
    mocker.patch("zf80.cli.raced", return_value=({}, {"block:main/entry": 1}))
    file = tmp_path / "calls.counts"

    main([str(program), "--tune", str(file)])

    assert json.loads(file.read_text()) == {"block:main/entry": 1}, (
        "a file from a race the level won should hold counts and nothing else"
    )


def test_cli_builds_with_the_settings_in_the_file_without_racing_again(program, tmp_path, mocker):
    file = tmp_path / "calls.counts"
    file.write_text(json.dumps({"block:main/entry": 1, SETTINGS: {"inline_limit": 8}}))
    racing = mocker.patch("zf80.cli.raced")
    compiling = mocker.spy(cli, "compile_source")

    main([str(program), "--tune", str(file)])

    assert (racing.called, compiling.call_args.kwargs["level"], compiling.call_args.kwargs["measured"]) == (
        False,
        replace(DEFAULT, inline_limit=8),
        {"block:main/entry": 1},
    ), "a build from an existing file should take its settings and counts as they are"


def test_cli_builds_the_same_image_twice_from_one_tune_file(program, tmp_path):
    file = tmp_path / "calls.counts"
    images = []
    for _ in range(2):
        main([str(program), "--tune", str(file), "-o", str(tmp_path / "calls.sna")])
        images.append((tmp_path / "calls.sna").read_bytes())

    assert images[0] == images[1], (
        "the build that raced and the one that read the file should be the same"
    )
