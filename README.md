# zf80

A minimal Forth-like language and an optimising whole-program cross-compiler
for the Z80. The design is in [DESIGN.md](DESIGN.md).

The language as the compiler accepts it today is described in
[LANGUAGE.md](LANGUAGE.md). Section 11 of the design tracks progress: all
fifteen benchmark kernels are ported, and together they cost 0.990 times
what x80cc's builds cost.

## Usage

```sh
uv run zf80 kernels/k_sum.zf
```

writes `kernels/k_sum.z80`, a 48K ZX Spectrum snapshot. `-o` chooses the
output file and `--org` the address of the image. `-Os` compiles for small
code, `-O3` for speed at any size; `-O2` is the default.

```sh
uv run python -m zf80.bench kernels --report
```

measures the benchmark kernels and prints their T-states and bytes beside
x80cc's, with the verdict on par. It takes the same level flags.

## Tests

```sh
uv run pytest
```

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
