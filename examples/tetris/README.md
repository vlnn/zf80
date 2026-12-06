# Tetris

A Tetris for the ZX Spectrum 48K that plays by itself. It shows the field,
the ghost of the falling piece, the next piece, lines that flash before
they go, and the score, lines and level. It reads no keys and makes no
sound.

```sh
uv run zf80 examples/tetris/tetris.zf -o tetris.z80
```

The build takes about two and a half minutes and gives 7.5K of code and
data. All figures on this page were measured at commit d7a472c.

## Where the game comes from

The rules and the player are those of `tetris.c`, the Tetris in C for the
machines x80cc builds for. That file is not part of this repository. Taken
from it:

- the seven-piece bag and its 16-bit xorshift generator, the wall kicks,
  the score table and the speed of each level;
- the player, which tries every rotation in every column and keeps the
  board that the El-Tetris weights of Yiyuan Lee like best;
- the layout of the screen, which is that of its Spectrum section.

What is different here:

- There is no title screen and no game for a person. The machine starts
  playing at once and starts again when a game ends.
- A tick is a loop of port reads, not a wait for the frame, because there
  is no interrupt handler yet. `tick-passes` sets its length.
- The score is kept as two cells, the ten-thousands and the rest. Printing
  a double would need a 32-bit division, which the language does not have.
- Every redraw compares the whole field with what is on the screen. The
  original redraws only the cells the piece covered and covers.

## Why the big words say NOINLINE

At `-O2` every word that does not call itself is inlined into its callers,
so a program of this size becomes one very large `main`. The eighteen big
words end in `; noinline`, which keeps each of them a call.

They used to be kept calls by a vector each: declared with `VECTOR`,
defined as `do-…` and joined to its name once, in a word `wire`. The
figures are from that time. The game without the screen was also written
without vectors. Its stock build was stopped after fifteen minutes at
commit b68d3f9 and after seventeen at d7a472c, unfinished both times. The
other figures are from b68d3f9 only. With the cost tuning skipped that
build took 14 seconds, came to 24.6K and played the reference game in 843
million T-states. With the vectors the stock build took 13 seconds, came
to 4.4K and played it in 191 million. With `NOINLINE` in place of the
vectors the whole program came to 7 420 bytes where it was 7 601.

A word kept a call passes at most three values each way. `fits` and
`place` take the offset of a piece's blocks where the original takes the
piece and its rotation, and `place` reads the value to write from the
variable `ink`.

## How it is checked

`tests/test_examples.py` checks three things.

- The file parses and every word in it is known. This runs with the suite.
- One tick of the delay takes a fiftieth of a second, 69 888 T-states give
  or take a tenth. This runs with the suite, because the cost of a loop is
  the compiler's to change: an empty loop of 4 900 passes took 68 994
  T-states at commit b68d3f9 and 17 334 at d7a472c.
- A game of 60 pieces ends as `tetris.c` ends it when built for its own
  test machine: 21 lines, 1 400 points and the same board, cell for cell.
  This needs `ZF80_EXAMPLES=1` and takes about two and a half minutes:

  ```sh
  ZF80_EXAMPLES=1 uv run pytest tests/test_examples.py
  ```

  The test sets `test-pieces` to 60 and `tick-passes` to 1 in a copy of
  the source. The reference figures come from `tetris.c` compiled with gcc
  for its test machine, not from x80cc.

Checked by hand and not by a test: the snapshot, read back from the `.z80`
file into the emulator core the tests use, played for three hours of
Spectrum time, through several games that ended and started again, with a
score that passed 65 535. An idle tick measured 69 523 T-states there.

Not checked: the snapshot has not been loaded in a full Spectrum emulator.
The text is drawn from the ROM's font, which the test emulator does not
have, so the letters have only been seen in a stand-in font.

## What to expect

- The machine stops for about a second at each new piece while it chooses
  a place: a piece costs 3.5 million T-states, drawing included.
- A tick on which the field is redrawn takes about 190 000 T-states,
  nearly three frames, so the game runs slower than its fifty ticks a
  second suggest.
