"""Trying a few global settings in the emulator and keeping the fastest.

The estimate weighs one rewrite of one word at a time. Some settings act
on the whole program, and what they are worth only shows when it runs:
how large a word may be and still be written into several callers, whether
a loop's test is copied to its bottom, whether loops are written out. A
program that returns is built with each, run, and the fastest is kept.
"""

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from zf80.compiler import compile_source, measured_block_counts
from zf80.errors import CompileError
from zf80.harness import executed
from zf80.levels import SMALL, Level
from zf80.machines import Machine

SETTINGS = "settings"
RACED: tuple[dict[str, int | None], ...] = (
    {"inline_limit": 8},
    {"inline_limit": 24},
    {"copied_test_limit": 0},
    {"unroll_limit": 0},
)

Settings = dict[str, int | None]


def contenders(level: Level) -> list[Settings]:
    """What to try: the level as it is, then each raced setting that
    differs from it. The small level is for size and is not raced."""
    if level == SMALL:
        return [{}]
    differing = [
        settings
        for settings in RACED
        if any(getattr(level, name) != value for name, value in settings.items())
    ]
    return [{}, *differing]


def fastest(times: Sequence[int | None]) -> int:
    """Which of the runs took fewest T-states; the first of those that tie,
    so the level as it is wins unless something beats it. None is a
    contender that did not build."""
    ran = [index for index, time in enumerate(times) if time is not None]
    return min(ran, key=lambda index: times[index])


def raced(
    source: str, level: Level, machine: Machine, org: int, path: Path | None = None
) -> tuple[Settings, dict[str, int]]:
    """The settings the program ran fastest with, and the block counts
    measured with them, which are what a build with them is tuned by."""
    tried = [
        _run(source, replace(level, **settings), machine, org, path, must_build=not settings)
        for settings in contenders(level)
    ]
    winner = fastest([time for time, _ in tried])
    return contenders(level)[winner], tried[winner][1]


def _run(
    source: str, level: Level, machine: Machine, org: int, path: Path | None, must_build: bool
) -> tuple[int | None, dict[str, int]]:
    """The T-states the program takes when built at `level` and tuned by
    its own counts, with those counts. A contender that does not build has
    no time; the level as it is has to, and says why not."""
    try:
        counts = measured_block_counts(source, level, machine, org, path)
        assembly = compile_source(
            source, org=org, level=level, measured=counts, machine=machine, path=path
        )
    except (CompileError, ValueError):
        if must_build:
            raise
        return None, {}
    ran = executed(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    return sum(ran.ticks.values()), counts
