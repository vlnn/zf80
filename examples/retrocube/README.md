# Retrocube

A cube turning in space, drawn in the characters of the ZX Spectrum's
screen, each face in a character of its own. It is a port of
[retrocube](https://github.com/mitosu-me/retrocube), which draws the
same cube on a terminal in C. Every number in it is a whole one of 16
bits. The cube swings by itself, as the original's does, and four keys
turn it by hand as well: Q tips its front up and A down, P swivels it to
the right and O to the left.

![The cube at 300 moments drawn by chance](retrocube.gif)

The picture is the cube at 300 moments drawn by chance, three tenths of
a second each, in every other one turned by hand as well. On the machine
it does not jump so: it turns a little from each picture to the next.
The six characters are in shapes drawn for the picture, since the ROM's
are not in this repository. The cube a minute after the program starts,
as characters:

```
                  ===
               ======
           ===========
         .============
         ..===========
        ...============
        ...============
       .....============
        ....============
        ....============
        .....============
         ....=========%%
         .....====%%%%%%
          ....=%%%%%%%%
          ....%%%%%%%%%
          ...%%%%%%%%
           .%%%%%
           .%%
```

```sh
uv run zf80 examples/retrocube/retrocube.zf -o retrocube.z80
```

The build takes about a minute and gives 5 105 bytes of code and data.
Over its first 500 pictures the program takes 245 thousand T-states a
picture, which is 14 pictures a second; the original draws at most 20.
Built with `--machine 128k` it is the same program: it needs no page of
RAM. The figures are of the program as it is now, built by the compiler
at commit bbb7a60.

## Where it comes from

Taken from the original, which is not part of this repository:

- the way a picture is made: a ray for every character of the screen,
  tried against the faces of the cube, the nearest of which it shows;
- the six characters, and which face has which;
- the cube turned from rest for every picture, about x, then y, then z;
- the way it turns when no speed is asked for: it swings four radians
  each way about each axis, about each at a pace of its own.

What is different here:

- **The screen.** A terminal has twice as many characters across as the
  Spectrum's 32, each half as wide as it is tall. Here a character is a
  cell of eight pixels each way, the cube is 96 pixels along an edge, and
  its centre is the middle of the screen.
- **Whole numbers.** The original turns the cube with `sin` and `cos` in
  floating point. Here an angle is a number of 16 bits of which all
  65 536 are a full turn, a sine is in 256ths out of a table of 65, and
  a length is in pixels.
- **Three arms for eight corners.** The original turns the eight corners
  and rounds each to a whole character. Here the cube is three arms, the
  ways from its centre to the middles of three faces, and a corner is
  the centre and each arm one way or the other. So opposite faces stay
  alike however the arms are rounded, and the faces fit edge to edge.
- **No depth.** The original works out how deep a ray meets the plane
  of each of the six faces and keeps the nearest face it lies in. Seen
  without perspective, the nearest is always the one face turned toward
  the eye that the ray passes through, so the program asks only that.
  The model the program is checked against works the depths out.
- **Edges.** In the original a ray that passes exactly along the edge
  between two faces is in neither, and shows the face behind them; some
  of its stray characters come from that. Here it shows one of the two.
- **Time.** The original counts pictures, and waits so that there are
  at most 20 a second. Here the cube is turned to where the frame
  counter says it should be, so it turns as fast as the original's at
  its 20 however long a picture takes.
- **Chance.** The original draws a number by chance for each axis as it
  starts, and makes the paces from them. Here the three are 0.4, 0.75
  and 1.1 for ever, so the cube turns the same way every time, and for
  the tests.
- **No command line.** The speeds, the size and the centre that the
  original takes as arguments are constants at the heads of `motion.zf`
  and `cube.zf`. Turning at an even speed, which it does when a speed
  is given, is not ported.
- Only a cell that is to show another character is drawn. For the
  original, curses does that.
- **The keys.** The original is not steered. Here Q, A, O and P turn
  the cube by hand, after its own three turns: it is swivelled about y,
  then tipped about x, so the keys turn it up, down, left and right on
  the screen however it has swung. A key turns it a full turn in four
  seconds, however long a picture takes. That is two more turns of each
  arm for every picture, held or not: it took a picture from 229
  thousand T-states to 245 and the program from 4 413 bytes to 5 105.

## How a picture is made

A ray goes straight into the screen through the middle of a cell. Of the
cube's six faces, the first it can meet is one of the three turned
toward the eye. Those three meet in the corner of the cube nearest the
eye, and three edges run from that corner, one back along each arm. Each
of the three faces lies between two of the edges.

How far *beside* an edge a point of the screen lies is the area that the
edge and the way from the corner to the point span: nothing on the
edge's own line, more with every pixel to one side and less to the
other. A ray meets a face when it is beside the edge on one side of the
face by nothing or more, beside the edge on the other side by nothing or
less, and beside neither by as much as the face's own area on the
screen. Then the cell shows the face's character. A ray that meets none
of the three shows a blank.

Where the ray is, is kept as those three numbers, one for each edge. A
step to the next cell adds the same to each wherever the ray is, so the
ray is aimed once a picture, with six products, and then moved a cell at
a time with three additions.

## How the source is laid out

`retrocube.zf` holds `main` and includes the rest. Each module is a file
of its name, and each file includes the ones it uses.

| File | What it holds | Words in words, at the deepest |
|---|---|---|
| `cells.zf` | the size of a cell, the middle of the screen | 1 |
| `angle.zf` | the sine of an angle, and 256ths rounded | 4 |
| `motion.zf` | the three angles of a moment | 2 |
| `hand.zf` | the keys, and how far they have turned the cube | 2 |
| `cube.zf` | the arms, turned, and how each face faces the eye | 3 |
| `ray.zf` | where the ray is, and the face it meets | 4 |
| `picture.zf` | what each cell shows, and the part of the screen looked at | 6 |

A word is written in the body of another, as its subword, when that word
and its subwords are all that use it. In `picture.zf` that puts the word
that finds a cell's row and column six deep, under `show`, `scan`,
`scan-row`, `put` and `draw`. `cells.zf` is no module: its two words and
two constants keep their plain names.

## The short cuts

The program was first written with every sum done in full for every
cell of the screen, and then made faster a step at a time. Each step
leaves every picture as it was, bit for bit. The times are for a
picture, at `-O2`, measured as each step went in over the same eight
pictures, four frames apart from frame 1004; the versions between are
not in this repository.

| Step | Thousand T-states | Pictures a second |
|---|---|---|
| The ray aimed afresh at every cell of the screen | 7 990 | 0.4 |
| The ray moved from a cell to the next | 476 | 7.3 |
| Only the part of the screen the cube is in | 201 | 17.4 |
| Each edge worked out once a picture | 195 | 17.9 |

The program as it is now takes 213 thousand over the same pictures. It
shows an edge between two faces as one of them where those versions
showed a blank, which took it to 193 thousand, and it turns the cube by
hand as well, which is the rest. Left to turn from its start it takes
more, the 245 thousand above: how long a picture takes goes with how
much of the screen the cube covers and how many cells change.

- **Moving the ray.** `ray.aim` works out the three numbers of a ray
  from six products. `ray.right` adds to each what a step to the next
  cell adds, and `ray.return` what a step to the next row does.
- **The stage.** The cube reaches as far from its centre, across and
  down, as its three arms together do. The rows and columns beyond that
  hold none of it, and are looked at only if they held some of it in the
  last picture.
- **The arms by their numbers.** The three words that run for every
  cell name the arms 0, 1 and 2, so that where an arm's numbers are
  kept is worked out when the program is built. Written as a loop over
  the arms, which `-O2` did not write out there, a picture took 609
  thousand T-states in place of 201.

`cube.after`, which leads from an arm to the next, has no `IF` in it for
the same reason: the compiler works a sum of constants out, and leaves a
test of one for the program to make.

## How it is checked

`tests/retrocube_model.py` is the cube worked in Python, number for number
as LANGUAGE.md defines the words, with none of the short cuts: every ray
is tried against all six faces, the depth at which it meets each is
worked out as a fraction, and the nearest wins.
`tests/test_example_retrocube.py` checks the program against it.

- A sine, the three angles of a moment and the arms as they are turned,
  by themselves and by hand, are the model's, for a sample of each. The
  test includes the example's modules under a `main` of its own. This
  runs with the suite.
- Each of the four keys, held, turns the cube its own way by 320 of the
  65 536 in a turn for every frame gone, and two keys that turn it
  opposite ways leave it. The keys are those of the test's own keyboard
  port. This runs with the suite too.
- After eight pictures of the cube turned many ways, each drawn over
  the last, the screen is the model's picture of the last, byte for
  byte. One of the eight has a ray exactly along an edge, one a face
  seen edge on, and the last the cube turned by hand.
- Two seconds after the program starts, every row of the screen is that
  row of the model's picture for one of the frames so far. Which frame
  a picture is of depends on how long the ones before it took, and a
  picture is drawn row by row over the last, so that is all that can be
  said of a moment.

- `retrocube.gif` holds, picture for picture, the cube as the model
  draws it at its 300 moments by chance: every tenth is checked with the
  suite, and the rest with the two tests below.

Those two need `ZF80_EXAMPLES=1` and take some minutes:

```sh
ZF80_EXAMPLES=1 uv run pytest tests/test_example_retrocube.py
```

Checked by hand and not by a test:

- The 300 moments of `retrocube.gif`, each drawn by the program over
  the picture of three frames before, are the model's byte for byte at
  `-O2`, at `-Os` and at `-O3`. So are 1 000 others, every other one
  with the cube turned by hand, with the program built
  without the compiler's cost tuning, which takes seconds. Before the
  keys were added, of the first 400 tried, 71 had a ray exactly along an
  edge between two faces, where the program showed a blank and the model
  the face behind; of the next 2 000, one had a face seen edge on. Both
  are settled since, and each is one of the eight pictures of the test.
- At `-Os` a picture takes 304 thousand T-states, 11 a second, in 4 864
  bytes; at `-O3` 244 thousand in 5 227.
- Built for the 128K, no word is moved to a page.
- `retrocube.gif` read by Pillow, which had no part in writing it, is
  the model's 300 pictures.
- Against the original itself: its own `draw.c`, `objects.c` and
  `vector.c`, built with a stand-in for curses, with a pixel for each
  character and a cube as large as this one, then read at the middle of
  each cell. At the angles of 256 moments, 257 frames apart, 1 996 of
  the 55 914 cells of cube differ from the model's, 3.6 in a hundred.
  Every one of them is on an edge of the cube in one picture or the
  other: the original rounds each corner to a whole pixel three times,
  and the arms here are rounded as often, differently.

Not checked: the snapshot has not been loaded in a full Spectrum
emulator, so no key has been pressed on one, and the tests draw with a
made-up font where the machine has the ROM's. The times are those of the emulator the tests use, which does
not slow a write to the screen's memory as the machine does.

## What to expect

- The first picture takes over a quarter of a second: it draws every
  cell of the screen, blank or not, which wipes what was there.
- Left alone, the cube turns the same way every time the program
  starts. Its turning comes round after 65 536 frames, a little under
  22 minutes.
- A key is looked at once a picture, 14 times a second, and counts as
  held since the last look: a tap shorter than a picture can be missed,
  and one that is seen turns the cube by a picture's worth, about six
  degrees.
- An edge can jump by a whole cell from one picture to the next, as in
  the original: a character is all or nothing.
