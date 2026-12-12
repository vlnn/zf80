# Tetris

A Tetris for the ZX Spectrum 48K that plays by itself. It shows the field,
the ghost of the falling piece, the next piece, lines that flash before
they go, and the score, lines and level. It reads no keys and makes no
sound.

```sh
uv run zf80 examples/tetris/tetris.zf -o tetris.z80
```

The build takes about five and a half minutes and gives 6.2K of code and
data. The figures under "Why the big words say NOINLINE" were measured at
the commits named there; the others are of the program as it is now.

`tetris.zf` is the game's own loop. It includes `data.zf`, the numbers
and tables, `display.zf`, the screen, and `game.zf`, the pieces, the
board and the machine's play.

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
value `ink`.

## How it is checked

`tests/test_examples.py` checks three things.

- The file parses and every word in it is known. This runs with the suite.
- One, two and ten ticks end with the frame interrupt that many frames
  on, at every level. This runs with the suite. A tick is `SYNC`, the
  wait for the next frame. It used to be a loop of port reads counted out
  to last a frame, and every change to how the compiler built that loop
  changed the speed of the game: 1 280 passes at one time, 1 568 at
  another.
- A game of 60 pieces ends as `tetris.c` ends it when built for its own
  test machine: 21 lines, 1 400 points and the same board, cell for cell.
  This needs `ZF80_EXAMPLES=1` and takes about three minutes:

  ```sh
  ZF80_EXAMPLES=1 uv run pytest tests/test_examples.py
  ```

  The test sets `test-pieces` to 60 in a copy of the source, and the
  emulator's frames pass as the game waits for them. The reference
  figures come from `tetris.c` compiled with gcc for its test machine,
  not from x80cc.

Checked by hand and not by a test: the snapshot, read back from the `.z80`
file into the emulator core the tests use, played for three hours of
Spectrum time, through several games that ended and started again, with a
score that passed 65 535. That was with the tick of port reads the game
had then.

Not checked: the snapshot has not been loaded in a full Spectrum emulator.
The text is drawn from the ROM's font, which the test emulator does not
have, so the letters have only been seen in a stand-in font.

## What to expect

- The machine stops for a little under a second at each new piece while
  it chooses a place: a piece costs 2.9 million T-states, drawing
  included.
- A tick ends with the frame it finishes its work in, and a tick on
  which the field is redrawn or a place is chosen has more than a frame
  of work. So the game runs slower than its fifty ticks a second suggest:
  its first 6 000 frames, two minutes, hold 3 221 ticks. The processor
  works for 54% of that time and waits for the frame for the rest.
