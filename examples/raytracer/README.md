# Raytracer

Two spheres over a chequered floor under one light, with their shadows,
drawn once on the ZX Spectrum's screen in black and white. Every number
in it is a whole one of 16 bits.

![The picture the raytracer draws](raytracer.png)

```sh
uv run zf80 examples/raytracer/raytracer.zf -o raytracer.z80
```

The build takes about three and a half minutes and gives 8.4K of code and
data. The program draws its picture in 71.6 million T-states, a little
over 20 seconds, and then the machine stops with the picture on the
screen. Built with `--machine 128k` it is the same program: it needs no
page of RAM. The figures are of the program as it is now, built by the
compiler at commit 869ef53.

## How the picture is made

The picture is made of blocks of two pixels by two, 128 across and 96
down. A row of blocks is a band. A ray goes from the eye through the
middle of a block, and the grid keeps two things for the block: what the
ray met, and how bright that is, from 0 to 64.

- A ray that meets a sphere is as bright as the sphere's surface faces
  the light there, and never darker than the scene is lit all round.
- A ray that falls meets the floor, in a light tile or a dark one. The
  tile is a quarter as bright where the way from it to the light passes
  inside a sphere. Beyond a certain depth the floor is one even haze.
- Any other ray meets the sky, which is brighter the higher it is.

A band is drawn when the band under it is traced. Each block becomes four
pixels by an ordered dither of eight by eight, as wide as a byte of the
screen and as tall as a cell of it, so a pixel's threshold is found from
where it is in its byte and its cell. A block on an edge is drawn corner
by corner: a corner takes the brightness of the block over or under it
when that block and the one beside the corner show the same thing, which
turns the steps of an edge into a slope.

## How the source is laid out

`raytracer.zf` holds `main` and includes the rest. Each module is a file
of its name, and each file includes the ones it uses.

| File | What it holds |
|---|---|
| `pixels.zf` | the screen's size in pixels |
| `whole.zf` | squares, products, a square root and a division in whole numbers |
| `ray.zf` | the ray through a pixel |
| `scene.zf` | the light, the floor's level and the sky |
| `ball.zf` | the spheres, and where a ray meets the nearest of them |
| `ground.zf` | the floor, and the shadows on it |
| `view.zf` | what a ray shows, and how bright that is |
| `grid.zf` | what each block shows, a band traced in spans |
| `picture.zf` | the dither, and the bytes of the screen |

A word is written in the body of another, as its subword, when that
word and its subwords are all that use it. So the words at a module's
own level are the ones another module uses, or more than one word of its
own, and `ground` has one: `brightness`. A module's numbers, tables and
values stay at its own level, whoever uses them.

## The short cuts

The program was first written with a ray for every block and every sum
done in full, and then made faster a step at a time. Each step but the
last leaves the picture as it was, bit for bit. The times are at `-O2`
and were measured as each step went in; the versions between are not in
this repository.

| Step | Million T-states |
|---|---|
| A ray for every block, and every sum done in full | 230.1 |
| A sphere is tried only for the rays that can reach it | 135.6 |
| The floor's depth is worked out once for a line | 128.8 |
| A ray's slant is worked out when a sphere asks for it | 123.5 |
| The grid keeps four rows at a time | 125.7 |
| Products and squares come out of a table | 107.0 |
| The division by the slant is a multiplication | 103.3 |
| A ray for every fourth block, and for those between where it matters | 72.7 |

The compiler has since come to halve a constant when it builds the
program, where it left that for the program to do as it ran, and the
program as it is now takes 71.6 million.

- **The rays that can reach a sphere.** `ball.survey` works out once, for
  each sphere, the least and the greatest `dx` and `dy` a ray to it can
  have. A ray outside those is not tried against the sphere. With a ray
  for every block that leaves 5 288 tries of 24 576.
- **Four rows.** Drawing a band looks at the rows over and under it and
  at no other, so each row is kept in the place of the row four before
  it. This costs a little time and takes 24K off the memory the program
  needs, which is what lets it fit under the paged window of the 128K.
- **A table of quarter squares.** `whole.quarters` holds ⌊n²/4⌋ for every
  n under 640. The square of a number is the quarter square of twice the
  number, and the product of two numbers is what the quarter square of
  their sum has over that of their difference. So a number to be squared
  has to be under 320 either way, and the sum and the difference of two
  to be multiplied under 640. They are in this scene; a scene much
  larger would need a longer table.
- **A table of reciprocals.** A ray can have one of 99 slants, and
  ⌊65535/slant⌋ fits a byte for each. The product of a distance and that
  byte is never over the quotient and at most one short of it, and what
  is left over says which. That is exact for every slant and every
  distance under 256, which is as far as a place on a ray is named.
- **Spans.** A band is traced at every fourth block. Where two traced
  blocks show the same thing, the block halfway between shows it too, as
  bright as the two together halved. Where they differ, the block
  halfway is traced. Each half is then filled the same way. This casts
  3 723 rays where there were 12 288. Three blocks show the wrong thing,
  and 1 135 blocks on the spheres are not as bright as their own ray
  would make them: all but 74 by 3 of 64 or less. After the dither 147 of
  the 49 152 pixels differ.

## How it is checked

`tests/raytracer_model.py` is the program worked in Python, cell for cell
as LANGUAGE.md defines the words, with none of the short cuts but the
spans: a product is a product, a division a division, and both spheres
are tried for every ray. `tests/test_example_raytracer.py` checks the
program against it.

- `*small` and `²` leave what `*` leaves, `ray.÷slant` what a division
  leaves, and `√` the whole root, for a sample of numbers. The test
  includes `whole.zf` and `ray.zf` of the example under a `main` of its
  own. This runs with the suite.
- The picture above is the one the model draws, and 3 723 and 147 are
  what the model counts. This runs with the suite.
- The screen the program leaves is the model's, byte for byte. This needs
  `ZF80_EXAMPLES=1` and takes about three and a half minutes:

  ```sh
  ZF80_EXAMPLES=1 uv run pytest tests/test_example_raytracer.py
  ```

Checked by hand and not by a test, at commit 616a81f: the same picture at
`-Os` and at `-O3`, and built for the 128K, where no word is moved to a
page. As it is now, at commit 869ef53, the picture is the same at `-Os`,
in 71.7 million T-states and 7.9K, and at `-O3`, in 71.5 million and
8.7K. The reciprocals were tried against a division for
every slant and every distance under 256.

Not checked: the snapshot has not been loaded in a full Spectrum
emulator. The times are those of the emulator the tests use, which does
not slow a write to the screen's memory as the machine does, so on the
machine the picture will take somewhat longer.

## What to expect

- The picture comes a band at a time from the top, each band when the one
  under it has been traced. The bands with a sphere in them come slower.
- The screen's colours are set to white on black before the first band.
  The pixels are not cleared: what was on the screen stays until a band
  is drawn over it.
