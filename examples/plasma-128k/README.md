# Plasma 128K

A colour plasma for the ZX Spectrum 128K. Each picture is drawn into
whichever of the 128's two screens is hidden and shown by switching
screens. Q, A, O and P steer it, and the AY plays Bach's Invention No. 4,
BWV 775.

```sh
uv run zf80 examples/plasma-128k/plasma-128k.zf --machine 128k -o plasma-128k.z80
```

The build takes about 22 seconds and gives 2 136 bytes of code and data,
1 248 of them the song. The comparisons with zt on this page were made at
commit 22fe75d; the sizes and times are of the program as it is now.

`plasma-128k.zf` is the program's own loop. It includes `screens.zf`, the
two screens and the flip, `plasma.zf`, the picture, `steering.zf`, the
keys, and `music.zf`.

## Keys

Q moves the plasma up, A down, O left and P right. Two keys give a
diagonal. The plasma keeps its heading when the keys are released, and
keys that give no direction, Q with A or O with P, leave it as it was. It
starts up and left.

## Where it comes from

The plasma is that of `examples/plasma-128k` in
[zt](https://github.com/vlnn/zt), and the music that of its
`examples/im2-bach`. Neither is part of this repository. Taken from them:

- the wave table, the colour of a cell, `wave[row+phase] xor
  wave[col+phase]` as bright paper, and the flip between the screens;
- the score, 312 sixteenths of two voices transcribed for zt from the
  Mutopia LilyPond source, and the player: a new step every eight frames,
  a zero period muting its voice.

What is different here:

- `main` ends with `window 7` where zt's says `7 bank!`. The flips write
  `#17` and `#1F` to `#7FFD` where zt's write `#07` and `#0F`: bit 4, the
  48K ROM, stays set as in every write of the compiler's own paging.
- There is no `DO … LOOP` and no `J`, so a row is a word of its own,
  `draw-row`. The rows count down, and a row is walked from its first
  cell to its last.
- A cell is not looked up twice in the wave table. Shifting and
  brightening go through the XOR, so `note-columns` works out the
  columns' half of every cell once a picture, 32 bytes of it, and a row
  is its own half XORed into each. A picture took 321 000 T-states when
  every cell was worked out whole.
- The flip waits for the frame with `SYNC`. zt's does not.
- zt's plasma has one phase and adds 1 to it. Here the columns and the
  rows have a phase each, and a step adds the heading to them. With no key
  touched the pictures are zt's.
- The music is not played in the interrupt handler. The handler counts
  the frame and cannot run a word, so `music.play-due-frames` plays the frames
  it has counted, and the program calls it once a picture, right after
  the frame it waits for.
- The border does not change colour. im2-bach changes it on every
  interrupt.
- One `play-or-mute` takes the voice. zt has a word for each voice.
- The song and the player are a module, `music`, in a file of their own,
  `music.zf`, which the program includes. The program uses two of its
  words, `music.start` and `music.play-due-frames`. The words that write
  to the AY are the library's `ay.zf`, which `music.zf` includes.

## How it is checked

`tests/test_example_plasma_128k.py` runs with the suite and takes about
two seconds. It checks that:

- page 7 is in the window from the first write to `#7FFD` to the last,
  and the flips change bit 3 and nothing else;
- with no key held, each flip shows the picture of its phase, the hidden
  screen holds the one before, and the pixels stay clear;
- each of Q, A, O, P and their pairs moves the plasma its way, a released
  key leaves its heading in force, and keys that give no direction change
  nothing;
- the AY is set up before the first frame, the 312 steps sound in order
  for eight frames each, the song starts again after the last, and five
  steps have the periods copied by hand from zt's score;
- a step sounds less than a quarter of a frame after the interrupt it is
  due at, which it does by a wide margin;
- the snapshot names the 128K as its machine.

The periods a step should sound are read from the table in the source, so
the test of the whole song checks the player and not the score.

Checked by hand and not by a test: the snapshot, read back from the
`.z80` file into the emulator core the tests use, with a frame interrupt
and the 128's paging, was compared with zt's own builds at its commit
fd3158b, run in zt's simulator. The first 34 pictures were those of zt's
plasma-128k, byte for byte. Over 2 519 frames, the whole song and the
start of its second round, the AY's registers in the middle of each frame
were those of zt's im2-bach.

Not checked: the snapshot has not been loaded in a full Spectrum emulator
or on a 128, and nobody has heard it.

## What to expect

- A picture takes about 38 000 T-states, a little over half a frame, and
  then waits for the frame, so the plasma takes fifty steps a second and
  the screens change between two pictures of the television, never part
  of the way down one. zt's build takes 5 490 000 T-states a picture.
- The keys are read once a step.
- A step of the song sounds from 391 to 609 T-states after its
  interrupt, a hundredth of a frame.
