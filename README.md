# zf80

[![CI](https://github.com/vlnn/zf80/actions/workflows/ci.yml/badge.svg)](https://github.com/vlnn/zf80/actions/workflows/ci.yml)

A minimal Forth-like language and an optimising whole-program cross-compiler
for the Z80. The design is in [DESIGN.md](DESIGN.md).

The language as the compiler accepts it today is described in
[LANGUAGE.md](LANGUAGE.md). Section 11 of the design tracks progress: all
fifteen benchmark kernels are ported, and together they cost 0.835 times
what x80cc's builds cost.

## Usage

```sh
uv run zf80 kernels/k_sum.zf
```

writes `kernels/k_sum.z80`, a 48K ZX Spectrum snapshot.

| Option | |
|---|---|
| `-o FILE` | the snapshot to write; a name ending in `.sna` chooses that format |
| `--format {z80,sna}` | the snapshot format, whatever the file is called |
| `--machine {48k,128k,scorpion}` | the machine to build for; on the last two, words can live in RAM pages |
| `-Os`, `-O2`, `-O3` | small code; the default, which buys speed at 32 T-states saved per byte; speed at any size |
| `--org ADDRESS` | where the image starts (default 0x8000) |
| `--map FILE` | write the address of every symbol, with its page if it is in one |
| `--profile` | run the program and print calls and T-states per word |
| `--tune FILE` | weigh code by how often it ran; counts are measured once, kept in FILE and reused |

`.z80` describes all three machines, `.sna` the 48K and the 128K.

A program reaches the hardware with `P!` and `P@`, keeps step with the
screen with `SYNC`, `FRAMES` and an exact `PAUSE`, and its `main` may
loop for ever.
`--profile` and `--tune` need a program that returns.

On the 128K and the Scorpion a program whose resident part does not fit
below #C000 gets its least often called words moved to RAM pages; zf80
names them on stderr. `; BANK n` and `; RESIDENT` after a definition
decide for a word by hand, and `BANK n` after data puts the data in a
page. `; WINDOW n` keeps a word resident and gives it page n to work on.
The compiler changes pages for every call that needs it.

```sh
uv run python -m zf80.bench kernels --report
```

measures the benchmark kernels and prints their T-states and bytes beside
x80cc's, with the verdict on par. It takes the same level flags.

## Examples

[examples/tetris](examples/tetris) is a Tetris for the 48K that plays by
itself, ported from `tetris.c`, a Tetris in C for the machines x80cc
builds for.

```sh
uv run zf80 examples/tetris/tetris.zf -o tetris.z80
```

[examples/plasma-128k](examples/plasma-128k) is a colour plasma for the
128K on its two screens, steered with Q, A, O and P, with a Bach invention
on the AY. It is ported from two examples of
[zt](https://github.com/vlnn/zt).

```sh
uv run zf80 examples/plasma-128k/plasma-128k.zf --machine 128k -o plasma-128k.z80
```

[examples/mined-out](examples/mined-out) is Ian Andrew's Mined-Out of 1983
for the 48K, ported from its BASIC and checked key by key against the
original running on the ROM.

```sh
uv run zf80 examples/mined-out/mined-out.zf -o mined-out.z80
```

[examples/raytracer](examples/raytracer) is a raytracer in whole 16-bit
numbers for the 48K and the 128K: two spheres over a chequered floor
under one light, with their shadows, drawn in 21 seconds and checked
byte for byte against a model of it in Python.

![The picture the raytracer draws](examples/raytracer/raytracer.png)

```sh
uv run zf80 examples/raytracer/raytracer.zf -o raytracer.z80
```

[examples/retrocube](examples/retrocube) is a cube turning in space, drawn
in the characters of the 48K's screen at 14 pictures a second; Q, A, O
and P turn it by hand as well. It is ported from
[retrocube](https://github.com/mitosu-me/retrocube), which draws it on a
terminal in C, and checked byte for byte against a model of it in
Python.

```sh
uv run zf80 examples/retrocube/retrocube.zf -o retrocube.z80
```

## Tests

```sh
uv run pytest
```

The examples are built and played in full only when asked, since that
takes minutes:

```sh
ZF80_EXAMPLES=1 uv run pytest tests/test_examples.py
```

Every pull request and every push to `main` runs the whole suite that
way, then builds the package and compiles the examples to `.sna`
snapshots; the wheel and the five snapshots are kept with the run.
A push to `main` also publishes them as a release, named after the
version in `pyproject.toml`, when that version has no release yet: to
release again, change the version.

## Download

Each [release](https://github.com/vlnn/zf80/releases) has the compiler
as a wheel and a source distribution, and beside it the examples as
snapshots that load in any Spectrum emulator: `tetris.sna`,
`mined-out.sna`, `raytracer.sna` and `retrocube.sna` for the 48K,
`plasma-128k.sna` for the 128K.

## Reproducing x80cc's published figures

zf80's performance bar is [x80cc](https://x80cc.zx-pk.com)'s benchmark suite.
The reproduction tests are skipped unless they are told where to find x80cc
and its kernel sources, neither of which is part of this repository:

```sh
SJASMPLUS=/path/to/sjasmplus \
X80CC=/path/to/x80cc/bin/x80cc \
X80CC_KERNELS=/path/to/kernels.c \
uv run pytest tests/test_x80cc_reproduction.py
```

x80cc needs [sjasmplus](https://github.com/z00m128/sjasmplus) 1.24.0 or
later.
