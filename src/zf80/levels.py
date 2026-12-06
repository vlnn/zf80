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
    `unroll_limit`: instructions a loop with a known count may grow to when
    its passes are written out one after another.
    `compact_routines`: runtime routines loop over their bits instead of
    spelling out each step.
    `ticks_per_byte`: T-states a rewrite that makes a word longer has to
    save, by the estimate, for each byte it adds.
    `short_jump_loss`: T-states a relative jump may be estimated to lose,
    over a run of its word, for the byte it saves; None takes every one.
    """

    name: str
    inline_limit: int | None
    copied_test_limit: int
    unroll_limit: int
    compact_routines: bool
    ticks_per_byte: int
    short_jump_loss: int | None


SMALL = Level(
    "s",
    inline_limit=8,
    copied_test_limit=0,
    unroll_limit=0,
    compact_routines=True,
    ticks_per_byte=0,
    short_jump_loss=None,
)
DEFAULT = Level(
    "2",
    inline_limit=None,
    copied_test_limit=4,
    unroll_limit=128,
    compact_routines=False,
    ticks_per_byte=32,
    short_jump_loss=32,
)
FAST = Level(
    "3",
    inline_limit=None,
    copied_test_limit=4,
    unroll_limit=256,
    compact_routines=False,
    ticks_per_byte=0,
    short_jump_loss=0,
)
LEVELS = {level.name: level for level in (SMALL, DEFAULT, FAST)}
