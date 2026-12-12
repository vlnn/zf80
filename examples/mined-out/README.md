# Mined Out

Ian Andrew's Mined-Out (Quicksilva, 1983) for the ZX Spectrum 48K, ported
from its BASIC. The player crosses a fenced field from the bottom to the
gap at the top. The mines are hidden, and a count at the top left says how
many are above, below and beside him. There are nine levels and one life.

```sh
uv run zf80 examples/mined-out/mined-out.zf -o mined-out.z80
```

The build takes about 22 seconds and gives 16 274 bytes of code and data,
4 000 of them the record of the player's steps. The size and the beeper's
half wave are of the program as it is now; the other figures on this page
were measured at commit 8d235bb.

## Keys

6 is left, 7 right, 8 up and 9 down, as in the original, and only one of
them at a time. At the title I shows the instructions. In the replay S
speeds it up and E ends it.

## What is ported

The program follows the listing section by section, a file for each, which
`mined-out.zf` includes; a comment at the right of each file's first line
names the BASIC lines it does. Ported as they are:

- the field and how its mines are laid, by the ROM's own random numbers
  from the ROM's own seed, so the mines fall where the original's fall;
- the screen as the board: a cell with any pixel set is a mine to the
  player and to the count, which is why the fence, a damsel and the bug
  all count, and why the words `GAP CLOSED` take mines away with them;
- the tick the game counts, and what hangs on it: the speed score, the bug
  and when it sets out, the spreader's two chances in a hundred, the wind
  that takes the map;
- the damsels and their 120 points, the gap of level 8 that opens between
  three mines, the cross of walls on level 9 and the 2 000 points of the
  rescue;
- one life, the replay, the highest score with its initials, and the choice
  of a level to start at with the bonus that goes with it;
- the colours, and the beeps with their length and their pitch to the
  nearest semitone;
- the pace. A tick with no key takes about three frames, a step sixteen,
  and a step next to a mine twenty, as measured in the original.

## What is not

- **The pictures and the words.** The sixteen pictures of the original
  and its sentences are Ian Andrew's and are not copied. The pictures here
  are this program's own, and so are the words where the original's are
  more than a label: the instructions, which are one page here for the
  original's five, the lines at a death, the congratulations. Plain labels
  such as `SCORE`, `GAME OVER` and `ACTION REPLAY` are kept. The count is
  headed `MINES NEAR`, because the original's heading is drawn with
  pictures of its own. The tune at a new highest score is another.
- **Some flourishes, beep for beep.** The runs of beeps and border
  colours at a new highest score, at the rescue and on the way into level
  9 last as long as the original's and are simpler.
- **The loader**, its `STOP THE TAPE` and its loading of the pictures.
- **Three things the BASIC does by accident.** Standing at the start
  until the bug has gone round the two steps recorded there stops the
  original with an error report; here the bug goes round again. The
  original lets the player's column go below 0 on the start row; here
  the player stops at column 0. The original keeps every step in a
  string that grows without end; here the steps after the two-thousandth
  are not recorded.
- **The lines against tampering**, which list the program when a variable
  is not what it should be.

## How it is checked

The original itself is the reference. Its tape was loaded with SkoolKit's
`tap2sna.py` and run on the 48K ROM in the emulator core the tests use. A
program that can read the screen played it twice and wrote down every key
it pressed, the tick the key was taken in, and what the game then showed.
The tape and that program are not part of this repository; the two runs
are:

- `tests/mined_out/all-nine-levels.json`: 281 steps through all nine
  levels to the rescue and 8 250 points, with five damsels saved, the
  spreader twice, the bug behind the player on level 7, the map blown away
  on levels 8 and 9, and the gap of level 8 opened;
- `tests/mined_out/deaths-and-restarts.json`: 112 steps with three deaths,
  a new highest score and its initials, a level refused and a level
  chosen, and the bonus of a game begun at level 2.

`tests/test_example_mined_out.py` presses the same keys in the port, in
the same ticks, and after every key expects the same level, score, place,
count of mines, tick and random seed, and in rows 1 to 21 the same cells
drawn in the same colours. Rows 0 and 21 hold words and are left out. For
this the port skips its waits and its sound; `unhurried` in the source is
what the test changes. Fifteen tests take about fifteen seconds, nine of
them the build. They also check that:

- at its own pace the port takes the frames the original took, within a
  tenth: it takes 29 827 for the original's 30 017, and 12 094 for
  12 315;
- a step takes sixteen frames and a step next to a mine twenty;
- the bug catches a player who stands still on level 7 at tick 74, which
  is what the listing says and neither run shows;
- S makes the replay shorter and E cuts it off.

Checked by hand and not by a test: the snapshot, read back from the
`.z80` file into the emulator core, was given the keys of both runs and
agreed after every one. Pictures of its screen were looked at beside the
original's. The beeper was timed: a beep of pitch 35 has half waves of
869 T-states where 886 are wanted.

Not checked: the snapshot has not been loaded in a full Spectrum emulator
or played by a person, and nobody has heard it. In the emulator core the
words are drawn in a stand-in font. What the two runs do not do is ported
from the listing and not compared: a death by the bug away from level 7,
the spreader laying a mine on the player once the map is gone, a game
begun at levels 3 to 8.

## Why so many words say NOINLINE

As in the Tetris, `; noinline` keeps a word a call. 59 words here end in
it, and so do four of the library's that the game uses. With the eighteen
small ones among them inlined, such as `at`, `show` and `wait`, the build
took a minute and a half and came to 26 700 bytes. Each was behind a
vector before the language had `NOINLINE`; without the vectors the
program was 19 418 bytes where it had been 20 039.

## What is heard

The original's beeps were not written down with its runs, so the port's
beeps are checked against the port: `tests/mined_out/beeps.json` holds,
after every key of both runs, how many beeps the game had asked for and a
sum over their lengths and pitches in order. It was written when every
flourish was still the listing's own line, and a test compares the game
with it since. It does not show that the listing was ported right; it
shows that nothing heard has changed.

## Numbers and names

The colours, the rows of the screen, the levels, the keys and the numbers
of the rules have names: `red white colours`, `bottom-row`, `gap-level`,
`mines-to-open`.

What the game says is data. Each of its 35 messages is a table with a
name: the row and the column, the paper, the ink and the style, and the
text. One word, `say`, prints any of them, so a notice in the code is
`msg-hiding-mines say`.

The flourishes that were a loop inside a longer word have names of their
own, `count-in`, `alarm`, `escape-rise` and six more, and `blip` is the
length of most notes.

Most other numbers are numbers still: where a picture is put, how many
cells a thing takes, how long a wait is and what a flourish plays, as in
the listing, whose `PRINT AT 21,19` and `BEEP .002,35` they port line
for line.

## What comes from the library

The game includes four files of the compiler's library and has no words
of its own for what they do: `screen.zf` for where a cell's pixels and
colour are, `io.zf` for the keyboard and the border, `sound.zf` for the
beeper, which was written for this game and moved there, and `text.zf`
for the cursor, the colour byte, letters and numbers. The game's own
pictures are put where the library's cursor is. `io.pressed`
also answers to ENTER and SPACE, as `INKEY$` does and the game's own
table did not.