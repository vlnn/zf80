# Plasma 128K

A colour plasma for the ZX Spectrum 128K. Each picture is drawn into
whichever of the 128's two screens is hidden and shown by switching
screens. Q, A, O and P steer it, and the AY plays Bach's Invention No. 4,
BWV 775.

```sh
uv run zf80 examples/plasma-128k/plasma-128k.zf --machine 128k -o plasma-128k.z80
```

The build takes about a second and gives 2 221 bytes of code and data,
1 248 of them the song. All figures on this page were measured at commit
22fe75d.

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
  `draw-row`, and both loops count down. The hidden screen is filled from
  its last cell to its first.
- zt's plasma has one phase and adds 1 to it. Here the columns and the
  rows have a phase each, and a step adds the heading to them. With no key
  touched the pictures are zt's.
- The music is not played in the interrupt handler. The handler counts
  the frame and cannot run a word, so `music.play-due-frames` plays the frames
  it has counted, and the drawing loop calls it once a row.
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
  due at;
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

- A picture takes about 321 000 T-states, four and a half frames, so the
  plasma takes eleven steps a second. zt's build takes 5 490 000 T-states
  a picture.
- The flip does not wait for the frame, as in zt, so the screens can
  change part of the way down the picture.
- The keys are read once a step.
- A step of the song sounds from 921 to 14 870 T-states after its
  interrupt, about a fifth of a frame at most.
