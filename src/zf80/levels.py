"""How much code size each optimisation level may spend on speed.

The levels share one pipeline. Each is a set of limits on the choices that
trade bytes for T-states, named as x80cc names its own.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Level:
    """`inline_limit`: instructions in a word that is still inlined at each of
    several call sites; None inlines everything.
    `copied_test_limit`: instructions in a block ending in a test that is
    still repeated wherever something jumps to it.
    `multiplier_additions`: additions spent on a constant multiplier before
    the multiply routine is called instead; None never calls it.
    `unroll_limit`: instructions a loop with a known count may grow to when
    its passes are written out one after another.
    `compact_routines`: runtime routines loop over their bits instead of
    spelling out each step.
    """

    name: str
    inline_limit: int | None
    copied_test_limit: int
    multiplier_additions: int | None
    unroll_limit: int
    compact_routines: bool


SMALL = Level(
    "s",
    inline_limit=8,
    copied_test_limit=0,
    multiplier_additions=4,
    unroll_limit=0,
    compact_routines=True,
)
DEFAULT = Level(
    "2",
    inline_limit=None,
    copied_test_limit=4,
    multiplier_additions=None,
    unroll_limit=0,
    compact_routines=False,
)
FAST = Level(
    "3",
    inline_limit=None,
    copied_test_limit=4,
    multiplier_additions=None,
    unroll_limit=0,
    compact_routines=False,
)
LEVELS = {level.name: level for level in (SMALL, DEFAULT, FAST)}
