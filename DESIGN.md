# zf80 design

Status: agreed design, 2026-12-05. Milestones 0 to 3 are done and milestone 4
is in progress (section 11).

zf80 is a new minimal Forth-like language and a whole-program cross-compiler
for the Z80. The compiler runs on a host machine, is written in Python, and
optimises for the speed of the generated code before anything else.

Syntax marked *provisional* was sketched during design and not argued over.
Everything else was decided explicitly.

## 1. Goals

- Generated code as fast as that of the best current optimising compiler for
  this CPU family (section 2).
- A language small enough to learn from one document, with no obligation to
  resemble standard Forth where that costs speed or clarity.
- Nothing of the language on the target: no interpreter, no dictionary, no
  names. The target receives machine code and data only.

Non-goals: standard compliance, interactive development on the target,
compile speed.

## 2. Performance bar

The reference is [x80cc](https://github.com/CityAceE/x80cc/), an optimising
C23 compiler that emits 8080-only instructions. Its
[benchmark page](https://x80cc.zx-pk.com/en/compare/) publishes 15 kernels
with Z80 cycle counts and code sizes, and the
[kernel sources](https://x80cc.zx-pk.com/bench/kernels.c) are downloadable.

### 2.1 Reference figures

x80cc 0.11.0 (r2563), flags `-O2 -fno-localise -fno-eval-loops`, measured on
a Z80 with z88dk-ticks.

| Kernel | Exercises | Cycles | Bytes |
|---|---|---:|---:|
| k_sum | running total in an int loop | 6 227 | 15 |
| k_fill | buffer write, then read back | 23 897 | 37 |
| k_bytes | rotating XOR over a byte buffer | 18 929 | 75 |
| k_crc | bitwise CRC-8 | 34 104 | 81 |
| k_sort | bubble sort of an int array | 153 634 | 193 |
| k_sieve | sieve over a byte array | 222 781 | 97 |
| k_string | string length and vowel count | 74 335 | 103 |
| k_muldiv | multiply and divide via runtime routines | 180 277 | 47 |
| k_struct | struct records in an array | 8 937 | 135 |
| k_calls | many small calls with several arguments | 24 637 | 65 |
| k_fib | recursive fib(15) | 217 952 | 30 |
| k_long | 32-bit arithmetic | 53 777 | 155 |
| k_memset | memset-style fill | 39 119 | 70 |
| k_columns | video-memory column writes plus a port | 152 088 | 101 |
| k_bits | bit-stream reader | 94 167 | 114 |
| **Total** | | **1 304 861** | **1 318** |

For context, the same page gives SDCC 4.6 a total of 1 965 749 cycles.

### 2.2 Definition of par

- Suite total within 10% of x80cc: at most 1 435 347 cycles.
- No single kernel worse than 1.5 times its x80cc figure.
- Code size is reported next to every figure and is not gated.
- Par is claimed at the default optimisation level, with the full Z80
  instruction set and self-modifying code in use.

### 2.3 Measurement

- Same method as x80cc: each kernel is built as its own program, the same
  program is built with an empty kernel, and the difference is the kernel's
  cost. Startup code never counts.
- Cycles are plain Z80 T-states, uncontended.
- Kernel inputs are runtime values. The compiler may not evaluate a kernel
  at compile time, matching x80cc's `-fno-eval-loops`.

Reproduction (milestone 0, 2026-12-05): the zf80 harness measures x80cc's
own builds at exactly the published figure for 14 of the 15 kernels. k_long
measures 53 657 against the published 53 777, which puts the reproduced
total at 1 304 741. The cause of that 120-cycle difference is not
established:

- x80cc's own 8080 runner reproduces its published 8080 figures for k_long
  and k_sum, built here from the same source with the same flags. The
  builds are therefore the ones x80cc measured.
- The eight opcodes only k_long executes all take their documented Z80
  T-states in the harness.

Each kernel returns a checksum in HL. Those values are recorded in
`zf80.x80cc_reference` and are the oracle for the zf80 ports.

x80cc's published figures use its default 8080 code. With its Z80
instructions, self-modifying spills and `-O3` enabled
(`-mcpu=z80 -fsmc-spills -O3`) the same suite measures 1 277 505 cycles in
the harness, about 2% lower. Par stays defined against the published table.

### 2.4 Rules for porting kernels

- Same algorithm, same data sizes, same result.
- Results are verified against the output of the x80cc-built binary.
- Idiomatic rewriting is allowed. Algorithmic upgrades are not: a bitwise
  CRC stays bitwise.
- Words that map to one Z80 instruction count as idiomatic. k_bytes rotates
  with `ROL8` where the C source writes `(x << 1) | (x >> 7)`.

## 3. Targets and output

| Machine | RAM | Notes |
|---|---|---|
| ZX Spectrum 48K | 48K | no paging |
| ZX Spectrum 128K | 128K | paged window at #C000 |
| Scorpion ZS-256 | 256K | 16 RAM pages |

- Paging is a data descriptor in a thin platform layer (ports, bit layout,
  page count). The three machines differ by a table, not by compiler code.
- All code runs from RAM. There is no ROM target.
- Output is a snapshot plus an annotated listing. `.z80` version 3 is the
  default because it can describe all three machines. `.sna` is available
  for 48K and 128K.

## 4. Language

### 4.1 Principles

- The data stack is a compile-time notation. It does not exist at runtime.
- Every word has a statically known stack effect. The compiler rejects
  anything else.
- A small core is known to the compiler. Everything else is a prelude
  written in zf80, which costs nothing after inlining.
- Short definitions are the intended style. Single-use and small words are
  always inlined, so factoring never costs T-states.
- A standard Forth feature earns its place only if it helps. Otherwise it
  is dropped or replaced.

### 4.2 Program structure

- The compiler reads the whole program before compiling any of it.
- Forward references are legal. Definition order does not matter.
- A word's own name is visible inside its definition, so recursion is by
  name.
- Duplicate names are errors.
- `main` is the entry point. Words unreachable from it are dropped.
- Top-level expressions are compiled and must fold to constants. The
  optimiser's constant folder is the only compile-time evaluator.
- Words are case-insensitive. Literals are decimal, `#FF`, `%1010` and
  `'A'`. There is no `BASE`. Hex is written with `#`, as addresses are on
  the Spectrum, where standard Forth has `$`; `$FF` is still read.

```forth
256 CONSTANT size
CREATE buf size ALLOT

: nip  ( a b -- b )            SWAP DROP ;
: sum  ( addr len -- total )   0  addr len WALK  C@ +  NEXT ;
: fill ( addr len val -- )     addr len WALK  val SWAP C!  NEXT ;

: fib ( n -- f )
  DUP 2 < IF EXIT THEN
  DUP 1- fib  SWAP 2 - fib  + ;

: main  buf size 0 fill  buf size sum  DROP ;
```

### 4.3 Signatures and names

The stack comment is the signature. It is checked by the compiler.

- Inputs start on the compile-time stack, and their names are also in
  scope. Using a name pushes that value.
- Signature names shadow global words inside the body.
- At the end of the word, the top items are the results. Anything beneath
  them must be the original inputs, untouched and in their original order,
  and is discarded. Any other leftover is a compile error.
- A word that never names an input must consume all of its inputs. This
  keeps the classic stack check for point-free words.
- Output names are documentation. They never bind.
- A width tag marks a byte: `( addr len:b -- total )`. A bare name is a
  16-bit cell.
- Signatures are optional, except on recursive words, words used as vector
  or dispatch targets, and `CODE` words. A word without one has its inputs
  inferred from what its body consumes.

Values produced inside a body are named with `{ a b }`, which pops from the
compile-time stack. `TO a` rebinds a name. Names are free: each one is a
label on a value the compiler already tracks.

### 4.4 Values and widths

- Two native widths: byte and 16-bit cell. Arithmetic wraps.
- Signedness is chosen by the word (`<` or `U<`), not by the value.
- Widths are inferred by range analysis: results of `C@`, masks, literals,
  loop bounds. Signature tags add to the inference across word boundaries.
- Prelude words are inlined before width inference, so each use is
  specialised. `NEGATE` on a byte and on a cell compile differently.
- 32-bit values are a convention: two cells. `D+ D- D2* D2/ D= D<` are
  compiler intrinsics built on the carry chain.
- Structs are compile-time offsets with no runtime cost.
- A flag is zero or non-zero. Where possible it lives in CPU flags and is
  never materialised.

### 4.5 Core words

| Group | Words |
|---|---|
| Stack | `DUP DROP SWAP OVER ROT` |
| Arithmetic, logic | `+ - AND OR XOR`, shifts, `ROL8` |
| Comparison | `= < U< 0=` |
| Memory | `@ ! C@ C!` |
| Ports | `P@ P!` |
| Conditionals | `IF ?IF ELSE THEN EXIT` |
| Loops | `TIMES WALK NEXT I`, `BEGIN AGAIN UNTIL WHILE REPEAT`, `DO LOOP +LOOP LEAVE` |
| Names | `{ }`, `TO` |
| Defining | `: ;`, `CODE`, `CONSTANT VARIABLE CREATE , C, ALLOT` |
| State machines | `VECTOR IS`, dispatch tables |
| Structure | `MODULE END INCLUDE` |
| 32-bit | `D+ D- D2* D2/ D= D<` |

`NIP`, `TUCK`, `2DUP`, `+!`, `NEGATE`, `>`, `MAX` and the like are prelude
definitions.

### 4.6 Control flow

- `IF` consumes its flag.
- `?IF` keeps the value when it is non-zero and drops it when it is zero.
- `n TIMES … NEXT` is the primary loop. `I` counts down from n−1 to 0. It
  compiles to `DJNZ` when the count fits a byte.
- `addr n WALK … NEXT` hands the body the address of each element in turn.
  A step variant for cells is *provisional*.
- `BEGIN` forms are unchanged from Forth.
- `DO … LOOP` remains as a general ascending indexed loop. It is the lowest
  priority for optimisation. The compiler reverses it when `I` is unused
  and turns `addr I +` into a walking pointer when it is used.

### 4.7 State machines

General execution tokens do not exist. Two constructs replace them, both
over words that share one declared signature.

- `VECTOR tick ( -- )` declares a retargetable word. `play IS tick`
  retargets it by patching a call operand. Calling `tick` costs a plain
  `CALL`, or a `CALL` plus a `JP` when there are many call sites.
- A dispatch table is a named list of words executed by index through a
  jump table. Its syntax is *provisional*.

### 4.8 Modules and attributes

- `MODULE name … END` groups words. `INCLUDE` pulls in files. Source files
  use the `.zf` extension.
- A definition in the body of another is its subword: what that word
  alone uses. It is named `word.name` outside it.
- Attributes are postfix, written `; INLINE` or fused as `;INLINE`.

| Attribute | Effect |
|---|---|
| `INLINE` | always inline |
| `NOINLINE` | never inline |
| `BANK n` | place in RAM page n |
| `RESIDENT` | keep in unpaged memory |
| `INTERRUPT` | compile as the interrupt handler |

A module accepts the same attributes and applies them to all of its words.

### 4.9 Assembly words

- `CODE` words are written with the encoder's own mnemonics.
- They declare input and output registers only.
- The compiler derives the clobber set from the instruction list, so a
  `CODE` word cannot misreport what it destroys.
- Ergonomics are deliberately minimal.

### 4.10 Library

All library code ships as zf80 source and is included only when used.

- Multiply, divide and the 32-bit runtime, as `CODE` words and intrinsics.
- Paging words.
- Text output: `EMIT TYPE ." S" CR AT CLS . U.`

Text output details:

- 32×24 character grid, drawn straight into screen memory.
- The `screen` base pointer defaults to #4000 and can be redirected to the
  128K shadow screen or an off-screen buffer.
- The font is read from the ROM at #3D00 as data. A `font` pointer can be
  redirected to an embedded or custom font.
- One current-attribute byte is written with each character.
- At the bottom of the screen output wraps to the top. There is no
  scrolling in the first version.

### 4.11 What changed from standard Forth

| Standard Forth | zf80 |
|---|---|
| `>R R> R@` | signature names, `{ }`, `TO` |
| `PICK ROLL DEPTH SP@` | removed; use names |
| `J` | removed; name the outer index |
| `?DUP IF` | `?IF` |
| `RECURSE` | call the word by its own name |
| `' EXECUTE DEFER` | `VECTOR`, dispatch tables |
| `IMMEDIATE`, `CREATE … DOES>`, `[ … ]` | removed; `INLINE` words and constant folding |
| define before use | any order |
| top-level code runs when read | top-level code must fold to constants |
| `FOR … NEXT` (meaning varies) | `TIMES … NEXT` |
| `BASE` | literal prefixes |

## 5. Compiler

### 5.1 Pipeline

1. Parse the whole program.
2. Resolve names and check signatures.
3. Inline prelude words, single-use words and small words.
4. Convert stack code to an SSA-style intermediate form.
5. Fold constants; infer widths; optimise loops (reversal, walking
   pointers).
6. Decide calling conventions across the call graph.
7. Allocate registers and spill slots.
8. Select instructions per width.
9. Peephole.
10. Place code and data in memory and banks.
11. Encode, then write the snapshot and listing.

### 5.2 Calls and spills

- There is no fixed ABI. The allocator picks each word's register signature
  to suit its callers and its body.
- Words proven non-recursive from the call graph keep spilled values in
  static slots, usually the operand bytes of their own instructions.
- Recursive words spill with `PUSH` and `POP` on the machine stack.
- Vector and dispatch targets that share a signature share one convention.

### 5.3 Register budget

The allocator owns every register: the main set, IX, IY, the alternate set
and the undocumented half-registers. This is possible because generated
code never calls the ROM and runs under its own interrupt handler.

### 5.4 Self-modifying code

Always allowed. Uses include spill slots inside instruction operands,
patched loop limits and vector retargeting. A flag to turn it off may be
added later.

### 5.5 Cost model and flags

- Z80 timing is exact, so the static cost model is nearly exact. The only
  unknown is how often each branch and loop runs.
- One exchange rate underlies every size-versus-speed choice: bytes paid
  per T-state saved.
- `-Os`, `-O2` and `-O3` set that rate, named as in x80cc so comparisons
  are like for like. A hard maximum-size limit sits beside them.

### 5.6 Encoder

The compiler has its own instruction model in Python. One table holds each
instruction's encoding, T-states, size and register effects. It drives cost
estimation, clobber derivation for `CODE` words, and binary output. No
external assembler is involved.

## 6. Runtime model

- One stack, on SP, holding return addresses and recursive spills.
- Interrupt mode 2 with zf80's own handler. The default handler increments
  a frame counter. A word marked `INTERRUPT` replaces it.
- SP is a valid stack whenever interrupts are enabled. Uses of SP as a
  data pointer appear only inside compiler-emitted `DI` … `EI` windows.
- The ROM is never called. Reading ROM data, such as the font, is allowed.
- There are no runtime checks: no stack-overflow, bounds or divide-by-zero
  detection.

## 7. Memory and banking

- On 128K and 256K machines the paged window is #C000–#FFFF.
- On real 48K and 128K hardware #4000–#7FFF is contended, and so are some
  128K RAM pages. Code there runs slower, so it receives cold data only.
- Code placement is automatic. Unpaged, uncontended memory is filled by
  hotness: loop depth by default, measured frequencies when a profile
  exists.
- The coldest call-graph clusters move to banks whole, so calls inside a
  cluster stay near. Cross-bank calls go through trampolines in unpaged
  memory.
- `BANK n` and `RESIDENT` override placement per word or per module.
- Data is banked only by attribute, because the compiler cannot track
  which page a pointer belongs to.
- On 48K, a program that does not fit is a compile error.

## 8. Profiling and tuning

- The compiler emits a symbol map.
- The emulator harness produces a per-word report of T-states and call
  counts. This is how hot words are found.
- An opt-in tuning mode runs a named entry point in the emulator, records
  branch and loop frequencies, and recompiles with those weights.
- Tuning races only a small fixed set of global settings, such as the
  inline budget. Results are written to a file so builds stay
  reproducible.

## 9. Testing

Development is test-first, with pytest.

| Layer | What it checks | Oracle |
|---|---|---|
| Pass tests | one compiler pass on the intermediate form | expected form, pure Python |
| Differential tests | compiled snippets, run in the emulator | a small reference stack interpreter that exists only in the tests |
| Ratchet | T-states and bytes per kernel | a committed baseline; any regression fails; x80cc figures alongside |

- The emulator is the [`z80`](https://pypi.org/project/z80/) package,
  which is machine-cycle accurate and has a Python API.
- Tests read results from registers and memory when the program reaches
  its exit trap.

Conventions for the Python code: uv for the project, pytest with heavy
parametrisation, pytest-mock for mocking, an explanatory message on every
assertion, many small well-named functions, and comments only where the
code cannot speak for itself.

## 10. Documentation

One `LANGUAGE.md`, written for human and LLM readers alike.

1. Differences from standard Forth come first, because both audiences
   arrive with standard habits.
2. A word reference with signatures, generated from the compiler's own
   word table.
3. Examples, each compiled and run in the emulator as a test.
4. A rejection list: what the compiler refuses, with the exact error text.

## 11. Milestones

| # | Scope | Kernels |
|---|---|---|
| 0 | Emulator harness; reproduce x80cc's published figures | n/a |
| 1 | Walking skeleton: parser, intermediate form, naive code generation, encoder, `.z80`; correctness only | k_sum |
| 2 | Register allocator and instruction selection | k_sum, k_fill, k_bytes at par |
| 3 | Inlining, per-word conventions, recursion | k_calls, k_fib |
| 4 | Width inference and loop optimisation | k_crc, k_sieve, k_sort, k_string, k_memset, k_columns, k_bits |
| 5 | Runtime library | k_muldiv, k_long, k_struct |
| 6 | Par gate on totals; `-Os` and `-O3` | all 15 |
| 7 | Banking for 128K and 256K, vectors, profiler report, tuning mode | n/a |

Banking and tooling come last because no kernel needs them.

### Progress

**Milestone 0, done.** The harness reproduces x80cc's figures (section 2.3).

**Milestone 1, done.** The pipeline runs end to end: lexer, parser,
SSA-style intermediate form, naive code generation, instruction table and
assembler, 48K `.z80` snapshot, and the `zf80` command.

- Language subset: colon definitions, signatures with named inputs, number
  literals, `+ -`, `DUP DROP SWAP OVER ROT`, `TIMES … NEXT` with `I`, calls,
  and the prelude words `1+ 1- NIP TUCK 2DUP 2DROP`.
- Code generation keeps every value in a static 16-bit slot. It is correct
  and deliberately slow: k_sum takes 106 667 T-states against x80cc's 6 227.
  That is the starting point for milestone 2.
- `entry` returns `main`'s top result in HL, which is how kernels report
  their checksum. `start` calls `entry`, then disables interrupts and halts;
  snapshots begin there.
- Recursion is rejected until milestone 3.
- Snapshots are checked by rebuilding memory from the file and running it in
  the emulator core. They have not been loaded in a full Spectrum emulator.

**Milestone 2, done.** `kernels/baseline.json` pins every ported kernel's
T-states and bytes; the tests fail when a measurement drifts.

| Kernel | zf80 T-states | zf80 bytes | x80cc T-states | x80cc bytes | Ratio |
|---|---:|---:|---:|---:|---:|
| k_sum | 5 010 | 8 | 6 227 | 15 | 0.80 |
| k_fill | 20 022 | 34 | 23 897 | 37 | 0.84 |
| k_bytes | 23 862 | 38 | 18 929 | 75 | 1.26 |
| Together | 48 894 | 80 | 49 053 | 127 | 1.00 |

How k_sum got there: 106 667 with static slots, 64 176 after optimising the
intermediate form, 7 028 with registers, 5 010 with a byte-wide counter.

What the compiler does now:

- Every call is inlined. Size-aware inlining arrives with the speed/size
  flags.
- Values are coloured onto HL, DE and BC. Wide additions and subtractions
  go through HL; steps of up to 3 become `INC`/`DEC` in the value's own
  register; a loop's test is copied to the end of its body.
- A counter starting at a constant up to 256 is stepped with an 8-bit `DEC`
  whose zero flag is the loop test.
- Byte values produced by one instruction and read only by the next stay in
  A and take no pair. Chains of byte operations run entirely in A.
- Edge moves between registers are sequenced as parallel moves, with
  `EX DE,HL` or `PUSH`/`POP` for cycles.

Language added in this milestone: `CREATE name n ALLOT`, `C@ C!`,
`addr n WALK … NEXT`, `AND OR XOR`, `ROL8`, and `2*` in the prelude.

**Milestone 3, done.**

| Kernel | zf80 T-states | zf80 bytes | x80cc T-states | x80cc bytes | Ratio |
|---|---:|---:|---:|---:|---:|
| k_sum | 5 010 | 8 | 6 227 | 15 | 0.80 |
| k_fill | 20 022 | 34 | 23 897 | 37 | 0.84 |
| k_bytes | 23 862 | 38 | 18 929 | 75 | 1.26 |
| k_calls | 29 021 | 68 | 24 637 | 65 | 1.18 |
| k_fib | 214 031 | 37 | 217 952 | 30 | 0.98 |
| Together | 291 946 | 185 | 291 642 | 222 | 1.00 |

Language added: `IF … ELSE … THEN`, `EXIT`, `<`, `>` in the prelude, and
recursion.

How calls work now:

- A word that can reach itself through calls keeps its calls and must have
  a signature. Every other call is inlined.
- Such a word takes up to three inputs and returns up to three results in
  HL, DE and BC.
- A value needed after a call, and only within the same block, is pushed
  just before its last use ahead of the call and popped into a new value
  afterwards. Its register is free in between and the copy that comes back
  may land in any pair. Other values needed after a call are pushed and
  popped around it.
- Comparisons subtract through A and need no particular register. When a
  flag only feeds the next branch, the branch reads the sign and overflow
  flags directly; a comparison with zero reads the sign bit alone.
- Adding or subtracting a constant larger than 3 goes through A a byte at a
  time, so it ties up no second pair.
- Stack slots that a loop or an `IF` leaves untouched keep their value, so
  named inputs stay valid after control flow.

How spilling works:

- When colouring fails, the least-read value competing for a register moves
  to a static slot. Each read loads a short-lived copy just before it and
  each definition stores just after; allocation is retried until it fits.
- A spilled block parameter stops being a parameter: every jump into the
  block stores the argument instead.
- A word that can be re-entered pushes its slots around each call, with
  `EX (SP),HL` so that HL is undisturbed.
- No test program falls back to the slot-only code generator any more. It
  remains as a safety net for words with more than three inputs or results.

Known gaps:

- **Spilled code is correct but not tuned.** The choice of what to spill
  ignores loop depth, and a rotation of four values through a loop ends up
  with four slots and about 220 T-states an iteration. Slots are plain
  memory cells, not instruction operands as section 5.4 intends.
- **k_bytes is 26% behind, and the reason is loop unrolling.** x80cc's
  assembly for this kernel unrolls the read loop four times and the fill
  loop twice. Per byte, its loop bodies and zf80's are the same
  instructions; zf80 pays 14 T-states of loop control on every byte where
  x80cc pays it once per group. Unrolling belongs with the speed/size
  flags.
- **k_calls is 18% behind.** The loop index minus 50 is recomputed from
  the counter on every pass instead of being stepped, and the loop test
  after the `IF` cannot reuse the counter's flags.
- The `WALK` step variant, `DO … LOOP`, `?IF`, `CONSTANT` and `VARIABLE`
  are not implemented yet. `*` needs a literal on one side.

**Milestone 4, done.** All seven of its kernels are ported and return the
x80cc checksums, and every ported kernel is under the 1.5× ceiling; the
final figures are under "Loops" below. As first ported, only k_memset and
k_bits were within the ceiling:

| Kernel | zf80 T-states | zf80 bytes | x80cc T-states | x80cc bytes | Ratio |
|---|---:|---:|---:|---:|---:|
| k_crc | 76 012 | 116 | 34 104 | 81 | 2.23 |
| k_sort | 272 478 | 313 | 153 634 | 193 | 1.77 |
| k_sieve | 444 850 | 103 | 222 781 | 97 | 2.00 |
| k_string | 128 039 | 163 | 74 335 | 103 | 1.72 |
| k_memset | 55 317 | 59 | 39 119 | 70 | 1.41 |
| k_columns | 337 669 | 151 | 152 088 | 101 | 2.22 |
| k_bits | 137 824 | 116 | 94 167 | 114 | 1.46 |
| All twelve ported | 1 744 135 | | 1 061 870 | | 1.64 |

Language added: `BEGIN … UNTIL`, `BEGIN … AGAIN`, `BEGIN … WHILE … REPEAT`,
`=`, `0=` in the prelude, `@` and `!`, `U2/`, `*` by a literal, and
initialised data (`n C,`, `n ,`, `z" text"`).

What changed in the compiler:

- Spill victims are chosen by access cost per interference, with each loop
  level weighted by 8. A spilled constant is loaded afresh at each read
  instead of being kept in a slot, and a read right after a definition
  reuses the defined copy.
- `@` and `!` at a fixed address are direct 16-bit loads and stores; `C@`
  and `C!` at a fixed address use `LD A,(nn)` and `LD (nn),A`.
- Equality of two bytes compares the low bytes only.

Why these kernels are still slow, as far as the generated code shows:

- **Too many values are live at once.** Everything is inlined into `main`,
  so the values of an outer loop stay live across inner loops and compete
  for three pairs. These kernels still have spills inside loops.
- **Byte values take a whole pair.** A byte counter and a byte accumulator
  could share one pair as its two halves; the allocator only knows pairs.
- **Addresses are recomputed.** `flags j +` is rebuilt on every pass
  instead of a pointer being stepped. In k_sieve the inner loop costs about
  110 T-states a pass for that reason.
- **Loop control is paid per element.** Counts above 256 use a full 16-bit
  decrement and test (k_memset), and no loop is unrolled (k_crc's 8-bit
  inner loop, k_bytes).
- **k_crc tests bit 7 and then shifts.** x80cc's figure suggests it shifts
  once and branches on the carry; that has not been checked in its output.
- **k_sort multiplies by shifts and adds** and reads each array cell twice
  per comparison.

**Single registers (branch `half-registers`).** A byte value whose every use
reads one byte takes a single 8-bit register, so two such values share a
pair. A loop parameter, the values passed to it and its in-place steps keep
the same kind of register, which avoids a conversion on every pass.

On the same branch:

- A byte that is read as a cell only outside its hottest loop is widened
  into a fresh pair at that read, so it can stay in a single register
  inside the loop.
- A `TIMES` loop whose body never reads `I` steps its counter last, right
  before the jump back, where the step's zero flag is the loop test.
- A byte operation whose result only feeds the next branch is not stored;
  the branch reads the operation's zero flag.

| Kernel | Before the branch | Now | x80cc | Ratio now |
|---|---:|---:|---:|---:|
| k_crc | 76 012 | 46 621 | 34 104 | 1.37 |
| k_sort | 272 478 | 252 894 | 153 634 | 1.65 |
| k_sieve | 444 850 | 437 696 | 222 781 | 1.96 |
| k_string | 128 039 | 120 497 | 74 335 | 1.62 |
| k_memset | 55 317 | 55 314 | 39 119 | 1.41 |
| k_columns | 337 669 | 231 935 | 152 088 | 1.53 |
| k_bits | 137 824 | 105 584 | 94 167 | 1.12 |
| All twelve ported | 1 744 135 | 1 542 478 | 1 061 870 | 1.45 |

The five earlier kernels are within a few T-states of where they were.

**Loops (branch `half-registers`, second round; merged).** Every ported kernel is now under the
1.5× ceiling, and the twelve together cost 1.12× of x80cc.

| Kernel | Before this round | Now | x80cc | Ratio now |
|---|---:|---:|---:|---:|
| k_sum | 5 010 | 5 010 | 6 227 | 0.80 |
| k_fill | 20 013 | 20 013 | 23 897 | 0.84 |
| k_bytes | 23 861 | 23 861 | 18 929 | 1.26 |
| k_crc | 46 621 | 46 621 | 34 104 | 1.37 |
| k_sort | 252 894 | 167 245 | 153 634 | 1.09 |
| k_sieve | 437 696 | 263 514 | 222 781 | 1.18 |
| k_string | 120 497 | 102 657 | 74 335 | 1.38 |
| k_calls | 29 022 | 29 022 | 24 637 | 1.18 |
| k_fib | 214 031 | 214 031 | 217 952 | 0.98 |
| k_memset | 55 314 | 42 158 | 39 119 | 1.08 |
| k_columns | 231 935 | 174 135 | 152 088 | 1.14 |
| k_bits | 105 584 | 99 423 | 94 167 | 1.06 |
| All twelve ported | 1 542 478 | 1 187 690 | 1 061 870 | 1.12 |

What was added, each as a general pass rather than a kernel-specific fix:

- **Induction variables** (`induction.py`, on `loops.py`). A value built
  from a loop's induction variable by adding or subtracting something the
  loop never changes becomes a loop parameter of its own and is stepped:
  `flags j +` turns into a pointer. A counted loop can end on another
  induction variable that moves by the same amount, which lets the counter
  go. Block parameters that only feed themselves are removed.
- **Rewrites are chosen by estimated cost** (`tuning.py`). Each candidate is
  compiled, and it is kept only if the T-states of the generated code,
  with each loop level counted eight times over, go down. Stepping a
  pointer costs a register, so whether it pays depends on what else the
  loop holds; the estimate sees the spills that a rewrite causes.
- **Value ranges** (`ranges.py`). Bounds on every value are found by
  iterating to a fixed point, with branches narrowing what they tested. A
  less-than between values that are never negative reads the carry flag
  instead of sign and overflow, and against a whole number of pages
  compares the high byte alone. A count known to fit a byte is counted in
  one 8-bit register even when it is not a constant.
- **Spilled values are tried back in a register.** Values are moved to
  memory one at a time until the rest fit; a later choice often makes an
  earlier one unnecessary. After allocation succeeds each spilled value is
  retried, the most used first. This is what moved k_sort.
- **Wide adds and subtracts work between any pairs.** They no longer claim
  HL: a sum into DE goes through `EX DE,HL`, anything else a byte at a
  time through A. A multiple of 256 changes the high byte alone, so a
  pointer a page apart steps with `INC H`.
- **Short testing blocks are copied into the jumps that reach them**, which
  turns every loop tested at the top into one tested at the bottom, not
  only the counted ones. Blocks are laid out with each loop together.
- **Long count-only loops run as two nested 8-bit counts** in the halves
  of one pair: `DEC C / JP NZ` on every pass and `DEC B / JP NZ` once in
  256, instead of a 16-bit decrement and test.
- A byte fetched only to be tested stays in A; a cell access steps HL back
  only if the address is read again.

Known limits of this round:

- The cost estimate does not know trip counts or how often a branch is
  taken. In k_sieve it steps a second pointer in the outer loop that is
  then spilled across the inner one, which costs about 17 T-states a pass
  more than rebuilding the address would.
- A rewritten exit test compares against a value held in a register when
  the limit is an address plus an offset; the assembler has no operand
  for the low or high byte of a label yet.
- Range analysis is per value with narrowing by dominating branches; it
  does not follow values through memory.

Not done on this branch:

- IX, IY and the alternate set are still unused.
- No loop is unrolled (k_bytes, k_crc), and x80cc's k_string tests each
  vowel with one `CP` where zf80 still builds a flag in one arm.
- A cell read twice is fetched twice (k_sort's swap), and spill slots are
  16-bit cells even for byte values.
- Compiling is slower: each candidate rewrite and each spilled value costs
  another allocation of the function. The whole test suite takes about
  seven seconds.

**Flags and compares (branch `flags-in-branches`).** k_string was
28 322 T-states over x80cc, all but 778 of them in its vowel test; it is
now 746 over. The twelve together cost 1.07× of x80cc.

| Kernel | Before this round | Now | x80cc | Ratio now |
|---|---:|---:|---:|---:|
| k_sum | 5 010 | 5 010 | 6 227 | 0.80 |
| k_fill | 20 013 | 20 013 | 23 897 | 0.84 |
| k_bytes | 23 861 | 23 861 | 18 929 | 1.26 |
| k_crc | 46 621 | 42 525 | 34 104 | 1.25 |
| k_sort | 167 245 | 161 077 | 153 634 | 1.05 |
| k_sieve | 263 514 | 261 794 | 222 781 | 1.18 |
| k_string | 102 657 | 75 081 | 74 335 | 1.01 |
| k_calls | 29 022 | 27 732 | 24 637 | 1.13 |
| k_fib | 214 031 | 214 031 | 217 952 | 0.98 |
| k_memset | 42 158 | 42 158 | 39 119 | 1.08 |
| k_columns | 174 135 | 170 039 | 152 088 | 1.12 |
| k_bits | 99 423 | 93 063 | 94 167 | 0.99 |
| All twelve ported | 1 187 690 | 1 136 384 | 1 061 870 | 1.07 |

What was added:

- **Branches where a flag is produced** (`optimize.py`). A jump that hands
  a flag to a block that only tests it branches itself: on the flag when
  it is computed, straight to the chosen side when it is a constant.
  Branches and jumps skip blocks that only jump on. After inlining, a
  word that returns a flag from several exits and is tested by `IF`
  costs no flag: the true exits of `vowel?` jump to the count, and its
  last comparison is the branch.
- **Equality branches compare with `CP`,** which leaves A as it was.
- **A clean-up pass over each word's machine code** (`peephole.py`, on
  `effects.py`). `effects.py` says which 8-bit registers every
  instruction reads and overwrites; a test checks each entry against the
  emulator. From that the pass finds, over all paths, which registers
  hold the same byte and which are read later, and drops
  - a copy between registers that are already equal, so a byte compared
    with several constants is loaded into A once, also round a loop;
  - a register copy or constant load that nothing reads, where a return
    reads only the registers that carry results;
  - a jump to the instruction that follows it.
  The pass is part of code generation, so the cost estimate sees it.

With these the inner loops of k_string are instruction for instruction
x80cc's. What is left is the outer loop: both sums and the 16-bit pass
counter live in memory, and the counter is loaded again right after it
is stored (cheaper spills, below).

**Milestone 5, done.** All fifteen kernels are ported and return the x80cc
checksums. The suite costs 1 300 911 T-states against x80cc's 1 304 861,
which is 0.997×, inside the 10% of section 2.2; the worst single kernel is
k_bytes at 1.26×, inside the 1.5× ceiling.

| Kernel | zf80 T-states | zf80 bytes | x80cc T-states | x80cc bytes | Ratio |
|---|---:|---:|---:|---:|---:|
| k_muldiv | 134 921 | 307 | 180 277 | 47 | 0.75 |
| k_long | 25 610 | 187 | 53 777 | 155 | 0.48 |
| k_struct | 8 451 | 171 | 8 937 | 135 | 0.95 |
| The twelve earlier kernels | 1 131 929 | | 1 061 870 | | 1.07 |
| All fifteen | 1 300 911 | | 1 304 861 | | 0.997 |

zf80's byte counts include the runtime routines a kernel calls.

What was added:

- **Runtime routines** (`runtime.py`): multiplication and division in
  machine code, each taking HL and DE and returning in HL then DE, and
  each stating how large its arguments may be. Bytes multiply and divide
  in 8 unrolled steps, a divisor up to 128 skips the overflow test, and
  the general 16-bit forms take anything. Only routines that are called
  are part of the image. Each is checked against the emulator over the
  edges of its range.
- **`*`, `U/MOD`, `UM*`, `D+` and `D-` lower to pure operations**
  (`mul`, `mulhi`, `udiv`, `umod`, `carry`, `borrow`), so constants fold
  and range analysis bounds products, quotients, remainders and carries.
- **Expansion** (`expansion.py`), after inlining: a result whose range is
  a single number becomes that number; a constant multiplier becomes
  shifts and adds; a power of two as divisor becomes a shift or a mask;
  the rest becomes a call to the fastest routine that takes arguments
  this large. One call returns both cells of a double product, or
  quotient and remainder together.
- **Language:** `CONSTANT`, `VARIABLE`, `2SWAP`, `2OVER`; in the prelude
  `U/`, `UMOD`, `NEGATE`, `ABS`, signed `/MOD`, `/` and `MOD` (truncating,
  on top of `U/MOD`), `D2*` and `D=`.
- **`LANGUAGE.md`** describes the language as built. Tests run every
  example in it, check that it mentions every word the compiler knows,
  and check each listed error against the compiler's text. The word
  reference is written by hand, not generated as section 10 planned.

How the three kernels come out:

- **k_muldiv.** Ranges show `i` and `i 7 UMOD 1+` to be small, so the
  kernel calls the byte multiply, the byte-by-small divide and the
  cell-by-small divide. Of the 1 360 T-states a pass, about 1 010 are
  inside the three routines and 350 round them: the calls, and the pushes,
  pops and spills that keep values alive across them.
- **k_long.** `UM*` of a count below 50 and 1000 is shown to fit a cell,
  so it is shifts and adds and its high cell is 0. Only the low cell of
  the second total is returned, so its high cell is never computed. The
  first loop holds two doubles and a counter, five cells for three
  pairs, and costs about 390 T-states a pass, most of it spills.
- **k_struct.** The port steps a pointer by the record size. It first
  cost 10 403 (1.16×), because a pointer through which cells are read or
  written was tied to HL for its whole life and so ended up in memory;
  "Cells through a pointer" below is the fix. Written with an index,
  `i 5 * points +` at each access, the kernel costs 10 872 (1.22×): the
  product is rebuilt for every field, because induction variables are
  only recognised as a counter plus or minus something fixed.

**Cells through a pointer.** Two changes to how cells are reached, which
took k_struct from 10 403 to 8 451 and k_sort from 161 077 to 156 622:

- **An address no longer has to live in HL.** A cell is read or written
  through HL, and a value used as such an address used to be confined to
  HL from its definition to its last use. Two addresses alive together,
  `p` and `p 2 +`, then could not both be placed and one went to memory.
  Each access now gets a copy of its address for HL, and the address
  lives in any pair. That also leaves HL to arithmetic, which is what
  k_sort's fill loop gains from.
- **Staying in HL remains possible** where it is cheaper. A copy holds
  what its source holds, so the two may share HL, and the access then
  steps HL back as before. `placement.py` allocates with addresses kept
  out of HL first; if values end up in memory it also tries letting them
  stay, and keeps whichever code is estimated cheaper.
- **A value known to fit a byte is stored as a cell from one register,**
  its high byte written as zero. Two such values share a pair, which is
  what frees a pair for the pointer in k_struct's fill loop.

Decisions taken here that the design left open:

- Signed division truncates toward zero, as C does.
- The unsigned forms are the primitives (`U/MOD`), and the signed words
  are prelude definitions on top of them.
- A carry between the cells of a double is a value, 0 or 1, not a CPU
  flag handed from one instruction to the next. It costs about 30
  T-states more per `D+` than `ADC` would, and it lets every existing
  pass treat it like any other value.

Not done in this milestone:

- `D2/`, `D<` and `U<`.
- Routines do not declare which registers they destroy; every value live
  across a call is pushed and popped.
- The slot-only generator still takes over for a word with more than
  three inputs or results that is not inlined, and for a `main` that
  leaves more than three computed values.

**Milestone 6, done.** Par is a test, and the compiler has three levels.

- **The gate** (`par.py`, `tests/test_par.py`). The tests fail when the
  recorded costs of the kernels pass 1.10× of x80cc's total, when any
  kernel passes 1.5×, or when an x80cc kernel has no port.
  `uv run python -m zf80.bench kernels --report` prints each kernel's
  T-states and bytes beside x80cc's, the totals, and both verdicts.
- **Levels** (`levels.py`). `-Os`, `-O2` and `-O3` share one pipeline and
  differ in four limits. Section 5.5 planned a single rate of bytes per
  T-state; the estimate cannot price a choice that finely yet, so each
  kind of choice has its own limit.

| | `-Os` | `-O2` | `-O3` |
|---|---|---|---|
| Inlining a word used in several places | up to 8 instructions | always | always |
| Copying a block that ends in a test to where it is jumped to | only if it holds nothing but the test | up to 4 instructions | up to 4 instructions |
| Writing out the passes of a counted loop | never | up to 128 instructions | up to 256 instructions |
| Runtime routines | looped | each step spelled out | each step spelled out |

The fifteen kernels at each level, against x80cc's 1 304 861 T-states and
1 318 bytes:

| Level | T-states | Ratio | Bytes |
|---|---:|---:|---:|
| `-Os` | 1 414 919 | 1.084 | 1 456 |
| `-O2` | 1 292 321 | 0.990 | 1 834 |
| `-O3` | 1 290 527 | 0.989 | 3 102 |

Par is claimed at `-O2`. Against the figures before this milestone only
k_crc moved at `-O2`, from 42 525 to 33 935 (1.25× to 1.00×, and from 58
to 198 bytes): its inner loop of eight passes is written out. `-O3` also
writes out k_struct's summing loop (7 134 T-states, 1 056 bytes) and a
loop in k_memset.

What was added besides the limits themselves:

- **Unrolling** (`unrolling.py`). A loop qualifies when its header only
  tests a counter that starts at a constant and loses one a pass, that
  test is the only way out, and no other loop is inside it. It is copied
  once per pass, and the counter is a different constant in each copy.
  The tuner offers this like any other rewrite and keeps it only if the
  code is estimated cheaper. For k_columns' four-pass inner loop it is
  not, and the loop stays: written out, the kernel measures 204 855
  T-states against 170 039, because the loop's stepped pointers become
  four computed addresses.
- **No loop is computed when compiling.** A loop that reads no memory and
  takes only constants from outside would fold to its result once written
  out. Section 2.3 rules that out for kernels, and the compiler applies
  the rule to every program: such a loop is never unrolled. k_long's two
  loops and k_struct's filling loop are of this kind.
- **The estimate knows pass counts.** A block weighs the product of the
  pass counts of its loops, eight standing in where a count is not known.
  The counts are taken once, before rewrites hide how often a loop turns
  (a counter replaced by a pointer test, a counter moved to memory), and
  travel with the function through every rewrite.
- **A word's allocation is remembered by its content,** the compile-time
  debt recorded earlier. The test suite grew from 3 900 to 6 000 tests
  and takes about 50 seconds.
- **A word kept as a call for size** must take and leave at most three
  values. If it then cannot be given registers it is inlined after all.
- **Compact runtime routines** loop over their bits with B as the count.
  At `-Os` k_muldiv is 114 bytes where `-O2` takes 307.

Known limits of this milestone:

- A count that is not known still weighs eight. k_string's scanning loops
  really run 69 times a pass, so anything traded between them and the
  code round them is misjudged.
- Only whole loops are written out. A long loop is not unrolled by a
  factor, which is what k_bytes, k_memset and k_sieve's fill would need.
- `-O3` compiles slowly once a loop is written out: k_struct takes about
  15 seconds, nearly all of it in allocating the larger function.
- There is no hard limit on total size, which section 5.5 also names.

**Milestone 7, done** except for the points listed at its end. Vectors,
both snapshot formats for all three machines, words in RAM pages placed by
hand or by the compiler, the symbol map, the per-word profile and tuning
by measured counts are built. No kernel uses any of this, and the fifteen
kernels stand at 1 291 363 T-states (0.990×); k_calls moved from 27 732 to
26 774 through the better estimate described below.

- **Machines as data** (`machines.py`). A machine is its number of RAM
  pages and a list of fields, each saying which bits of the page number go
  to which bits of which port and what else that port must hold. The 128K
  is one field (#7FFD bits 0 to 2, with bit 4 set to keep the 48K ROM).
  The Scorpion adds a second (#1FFD bit 4 carries the page's bit 3). The
  paging routine, the emulation of paging in the harness, the pages `BANK`
  accepts and the snapshot headers are all derived from that table.
- **Banked words.** A word in a page stays a call and passes at most three
  values each way. A banked word reached from outside its page has an
  entry in resident memory:

  ```
  far:w    LD A,(page now) : PUSH AF : LD A,n : CALL page in
           CALL word:w : POP AF : JP page in
  page in  LD (page now),A : <the machine's port writes> : RET
  ```

  References from outside the word's page go to the entry, including the
  address `IS` stores in a vector. A call from the same page goes straight
  to the word, and a word only reached that way has no entry. The entry
  preserves HL, DE and BC, which carry the arguments and results, and
  restores whichever page the caller had, so banked words can call words
  in other pages and recurse. Measured cost of a call through the entry:
  245 T-states on the 128K and 425 on the Scorpion, plus 16 bytes of
  resident memory per entry.
- **What stays resident:** `main`, data, spill slots, vectors, runtime
  routines and the stack, which starts just below #C000 on a paged
  machine. Resident memory has to end 256 bytes below #C000, the room
  left to the stack, and a page holds 16K.
- **Automatic placement** (`banking.py`). A program that fits is built as
  before and nothing moves. When the resident part is too long:
  1. The words that may move are ordered coldest first. That excludes
     `main`, words marked `RESIDENT`, words placed with `BANK`, words
     passing more than three values, and words of fewer than 24
     intermediate instructions with their callees written in, for which
     the entry costs more than they free.
  2. How cold a word is comes from its estimated calls: the call counts
     of its callers times the pass counts of the loops the calls sit in,
     eight for a loop of unknown length. A word behind a vector counts as
     called by every vector call. With `--tune` the calls are measured
     instead: a build with every movable word in a page is run, and the
     entry counts go into the file beside the block counts.
  3. A binary search finds the shortest run of the coldest words that
     makes the program fit. Then each of the eight hottest words in that
     run is put back if the program fits without it. Every probe is a
     whole build.
  4. Code generation packs the moved words into pages in that order: each
     goes to the page with room that holds most of the words it calls or
     is called by, else to the first page with room. Since the optimiser
     inlines a moved word's own callees into it, a cold word takes its
     private helpers along.

  A generated program of 130 words that assembles to 20 545 bytes, 4 417 too
  many, builds for the 128K with 33 words in page 0. Neither of the two
  words in its loop moves, and it runs 3.4% slower than the same code
  would if it all fitted (276 796 T-states against 267 654). The build
  takes 42 seconds for its 16 probes.
- **Snapshots.** `.z80` version 3 for all three machines: hardware 4 with
  pages 3 to 10 for the 128K, hardware 10 with pages 3 to 18 and the
  55-byte header extension holding the last write to #1FFD for the
  Scorpion. `.sna` for the 48K (start address on the stack) and the 128K
  (PC, the #7FFD value and the five remaining pages after the first 48K).
  A Scorpion `.sna` is an error. Programs start with page 0 in the window.
- **Vectors.** `VECTOR name ( sig )` is a `JP` whose operand `word IS name`
  overwrites, so a call through it costs 10 T-states more than a direct
  call. A word a vector leads to is compiled as a word of its own even
  where its direct calls are inlined. An unset vector leads to a `RET`.
- **Symbol map and profile.** `--map` writes every symbol's address, with
  the page for symbols in one. `--profile` single-steps the program in the
  emulator and prints calls and T-states per word. Blocks carry the name
  of the word they were inlined from, so inlined code is credited to the
  word it was written in and prelude helpers count for their user. Code
  in pages shares addresses, so instructions are identified by location:
  the address, with the page above it. The entries and the paging routine
  have a row of their own, `(paging)`, which is what banking costs the
  program.
- **Tuning by measured counts.** `--tune FILE` weighs each block by how
  often it ran in an untuned build of the same program. The counts are
  written to FILE and read back on later builds, so a build repeats.
- **A closer estimate.** Measured counts first made k_bits worse, which
  showed where the structural estimate was wrong: code reached once in 256
  passes (the outer of two nested byte counts, the high-byte half of a
  16-bit comparison) is now marked and weighed 1/256. With that, measured
  and estimated counts tune all fifteen kernels to the same code.
- **Large words compile.** Automatic placement only matters for programs
  far larger than a kernel, and those took minutes: three passes scanned
  the whole word once per step. With a worklist for low-byte values, a
  heap for the colouring order and no substitution where a merged block
  has no parameters, the 20K program above compiles in 3.4 seconds
  instead of 29, and k_struct at `-O3` in 8 instead of 15. Generated code
  is the same at every level.

Decisions that differ from the plan in sections 7 and 8:

- **Words move only when they must.** Section 7 has resident memory
  filled by hotness as a matter of course. Here nothing moves while the
  program fits, because every moved word costs its callers 245 T-states a
  call.
- **Clusters are not formed explicitly.** A moved word carries what is
  inlined into it, and packing keeps callers beside callees. Nothing
  moves a group of words that call each other as one decision.
- **The search trusts that moving more leaves less behind.** That fails
  for a word whose calls take only constants: inlined it folds to almost
  nothing, as a call it costs its entry. Such a word can be moved in
  vain, and only the eight hottest moved words are tried without.
- **Placement after tuning can differ from placement when measuring,**
  since tuned code has other sizes. A word whose status changed then has
  no measured block counts and is tuned as if nothing in it ran.
- **Tuning does not race settings.** Section 8 has it try a small set of
  global settings and keep the fastest. It only replaces the weights.
- **Data was not banked** in this milestone; the record after it adds
  that. There are no dispatch tables.
- **Contended memory is ignored.** The harness counts no contention, and
  pages are filled in ascending order, though on real 128K hardware the
  odd pages are contended.
- **Interrupts are left alone** while a page changes. The byte that
  remembers the page is written before the port, so a handler that
  changes pages can restore the right one, but no such handler can be
  written in the language yet. The 128K ROM's own copy of the port value
  (BANKM) is not kept up to date; the 48K ROM that is paged in does not
  read it.
- **The stack's 256 bytes are a fixed guess.** Nothing measures how deep
  a program's stack goes, and deep recursion can still run into data.

Not verified: the snapshots for the 128K and the Scorpion have been
checked against the format specification and by running their pages back
through the harness, but not loaded in a full Spectrum emulator, and the
Scorpion's paging has not been checked against real hardware or a
Scorpion emulator.

**After milestone 7: data in RAM pages.** `BANK n` after `CREATE`'s
contents or after `VARIABLE` places the data in page n, after the page's
code, and it counts against the page's 16K when words are packed.

- **The rule is on the name.** Section 7 says the compiler cannot track
  which page a pointer belongs to, and it still cannot. What it can see
  is where a name is written: data in page n may be named only by a word
  placed in page n, whose page is in the window whenever it runs.
  Anything else is an error at the place of use. An address that leaves
  the page as a value is not followed.
- **Words of one page are inlined into each other.** A banked word used
  to be a call everywhere. With data reachable only from its page, the
  accessors beside it would each have cost a `CALL` and a `RET`. A word
  is now a call only for callers outside its page; it keeps its entry for
  those and disappears when there are none.
- **`WINDOW n`,** decided 2026-12-05 from the proposal in 14.2. A word
  with it stays resident and runs with page n in the window, so it may
  name that page's data. A loop over a page of data then changes pages
  once, where a resident loop calling an accessor in the page changed
  them for every item.
- **Calls are decided by the page a word runs with,** not by where its
  code is. `BANK n` and `WINDOW n` both make that n; a word with neither
  runs with whatever its caller had. The compiler generates every change
  of page: a reference to a word that must find a page in the window
  goes through the word's entry, which brings the page in, calls the
  word and puts the caller's page back. Only a call from code that runs
  with the same page goes straight to the word, and such words are
  inlined into each other. This is the one rule for banked words,
  `WINDOW` words, moved words, vectors and the call of `main`, which may
  say `WINDOW` itself. Tested for each direction: a `WINDOW` word calling
  another page and finding its data again, another page calling a
  `WINDOW` word and running on, two `WINDOW` words with different pages,
  recursion, and a vector.
- **A vector's jump is an instruction now.** It was assembled as bytes,
  had no timing, and made the profiler fail on any program that called a
  vector. That bug was there since vectors were added and was found by
  profiling the `WINDOW` tests.
- **Not built:** a page chosen at run time and moving data between pages,
  which stay proposed in 14.2.

**After milestone 7: loops in rounds, and what a rewrite has to earn.**
The fifteen kernels go from 1 291 363 to 1 220 257 T-states at `-O2`
(0.990× to 0.935× of x80cc) and from 1 850 to 2 090 bytes.

- **A counted loop runs in rounds.** x80cc's k_bytes tests its counter
  once in four passes; zf80 tested it every pass, and that was the whole
  gap. A loop with a known, even count now has its body twice between
  tests, with a new counter for the rounds; the old counter goes when
  nothing else reads it. Doubling a doubled loop gives four passes a
  round, so no larger factor is offered and each doubling is weighed on
  its own.
- **A rewrite is weighed by what it saves per byte it adds.** The tuner
  took any estimated gain at any size. It now takes a rewrite that is
  faster and no longer first, and a longer one only if it saves the
  level's T-states for each added byte: 32 at `-O2`, none at `-O3`. The
  figure was read off the kernels:

  | T-states per byte | Suite | Bytes |
  |---|---|---|
  | 0 | 0.925× | 3 964 |
  | 16 | 0.928× | 2 508 |
  | 32 | 0.935× | 2 090 |
  | 64 | 0.947× | 1 949 |
  | 128 | 0.956× | 1 825 |

  At 128 the suite is both faster and smaller than it was before any of
  this (0.990×, 1 850 bytes), because the same rule takes back unrolling
  that had cost many bytes for little.
- **The arm of an `IF` weighs half.** A block that a pass of its loop can
  go round is estimated to run on every second pass. A loop inside a
  loop is not such a block, though it may run no pass. Without this the
  estimate saw 4 T-states to gain from writing out k_crc's inner loop,
  where the run gains 5 000: the old tuner took it for those 4, and the
  new rule at first refused it. k_sieve's estimate is still more than
  twice its run, since its inner loop is entered on one pass in six.
- **A step from a value in use stays a step.** `p 1 +` followed by
  `1 +` was folded to `p 2 +`, which kept `p` alive beside `p 1 +` and
  turned the copies of a stepped pointer into pointers of their own. The
  fold now happens only when nothing else reads the link it skips.
- **`U<`.** Unsigned less-than is an operation of its own, always
  answered from the carry flag. It is the comparison addresses need.
- **Compile time doubled.** The kernels build in 4.4 seconds, 2.2
  before: every step of the tuner now also weighs the doubling of each
  loop.

| Kernel | Before | Now | Bytes before | Now |
|---|---|---|---|---|
| k_bytes | 1.26× | 0.94× | 37 | 76 |
| k_memset | 1.08× | 0.65× | 62 | 106 |
| k_columns | 1.12× | 0.95× | 124 | 176 |
| k_calls | 1.09× | 0.97× | 80 | 90 |
| k_crc | 1.00× | 0.96× | 198 | 145 |
| k_fill | 0.84× | 0.59× | 31 | 73 |
| k_sum | 0.80× | 0.60× | 8 | 25 |
| k_long | 0.48× | 0.40× | 187 | 226 |
| k_sieve | 1.18× | 1.14× | 106 | 156 |

`-O3` is at 0.923× and 5 423 bytes, `-Os` at 1.083× and 1 465.

**After milestone 7: addresses the assembler works out.** The fifteen
kernels go from 1 220 257 to 1 197 551 T-states at `-O2` (0.935× to
0.918×), at 2 048 bytes. `-Os` is at 1.059× and 1 419 bytes, `-O3` at
0.903× and 4 989.

- **A label moved by a number is one constant.** `b 3 +` loaded the
  label and added 3 at run time. The intermediate form now has a
  constant for a label with an offset, and the assembler adds.
- **The bytes of an address are operands.** A less-than test against an
  address loaded it into a register pair first. Its low and high byte are
  now the operands of the subtraction, so a loop that ends on an address
  needs no register for the limit and no load on each pass.
- **A loop bounded by an index ends on its pointer.** k_sieve's inner
  loop ran `while index < 1024` and stepped a pointer beside the index.
  When the pointer starts a constant distance above the index and both
  take the same step, `index < bound` is `pointer < bound + distance`,
  and the index can go: one register pair less and 9 T-states off each
  of 2 008 passes, since the index no longer has to be stepped. k_sieve
  goes from 1.14× to 1.04×.
- **What that assumes.** The two tests agree only while neither sum
  passes the top of memory. With a distance that is a number, the value
  ranges settle it. With one that is an address, only the layout can:
  the rewritten word records the label and the bytes that must lie
  between it and #FFFF (2 046 for `flags` in k_sieve), code generation
  passes that to the assembler, and the assembler refuses an image that
  breaks it. The compiler then builds the program again with no rewrite
  that assumes anything of the layout. An assumption of more than 16K is
  not made at all.
- **What k_sieve still pays.** Its outer loop keeps a count, a step and
  a pointer across an inner loop that needs HL, so the pointer is stored
  and loaded again on each of 1 022 passes though the inner loop is
  entered on 172 of them. That is about 33 000 T-states, and it needs a
  value to live in a register on one path and in memory on another.

**After milestone 7: ports and a `main` that does not end.** Decided
2026-12-05 from the first four points of the proposal in 14.1.

- **`P!` is `( value port -- )` and `P@` is `( port -- value )`.** The
  low byte of the value is written; the answer is a byte.
- **All sixteen bits of the port reach the bus.** The port goes through
  BC to `OUT (C),A` and `IN A,(C)`. The short forms that put A on the
  upper half are not used; whether the platform table may allow them for
  #FE stays open in 14.1.
- **Port access is left alone by every pass.** A port word is a call to a
  runtime routine marked as acting. Such a call is never worked out when
  compiling, and like any call it is never dropped, merged or moved
  across another effect. So every `P!` that runs makes its write, in
  order, and every `P@` asks its port again. One point went beyond the
  proposal: a read whose answer is dropped is still made, since reading
  a port can itself mean something to the hardware.
- **Checked at every stage.** The same programs are run on the
  intermediate form after lowering, after optimising and after tuning,
  by an interpreter with the harness's port model, and on the code at
  each level. Each must make the same writes in the same order and the
  same number of reads.
- **Written in place.** The two routines are four and five instructions.
  At `-O2` and `-O3` they stand where the call was: 44 T-states from one
  write to the next, where a call takes 71. `-Os` calls. Going through
  the routine's registers still costs: `LD BC,port : LD A,value :
  OUT (C),A` would be 29, and needs the allocator to put a value in BC
  and another in A on request.
- **`main` may loop for ever.** `BEGIN … AGAIN` in `main` compiled
  already. The harness gained `run_for`, which runs an image for a given
  number of T-states and hands back registers, memory and port writes as
  they stand. Each port write carries the T-state it was made at, so a
  test can check when the border changed. `zf80 --profile` and `--tune`
  say that the program did not return.
- **Not built:** `SYNC`, `PAUSE`, `lines` and the interrupt handler they
  need, which stay proposed in 14.1.

**After milestone 7: frames.** Decided 2026-12-05 from the proposal in
14.1: the interrupt handler, a frame counter, `SYNC` and `LINES`.

- **Interrupt mode 2 with zf80's own handler,** as section 6 has it, set
  up only in a program that uses `SYNC` or `FRAMES`. The handler counts
  the frame and returns: 73 T-states and the 19 of accepting the
  interrupt, with HL saved and the flags never touched.
- **Where the table goes.** The hardware puts an undefined byte on the
  bus, so all 257 entries of the vector table hold one byte, and the jump
  to the handler stands at the address made of that byte twice. Both lie
  outside the image and are written by the startup code. The table takes
  the page below the stack's last one and the jump sits just under it:
  #FE00 and #FDFD on the 48K, #BE00 and #BDBD on the paged machines,
  where they have to be in memory that is always there. That leaves the
  stack 255 bytes, and a program with the handler has to end below the
  jump. This settles the stack and table placement that section 12 listed
  as not specified.
- **`SYNC` is `HALT`, `FRAMES` is `LD HL,(nn)`.** One instruction reads
  the counter, so the interrupt cannot fall between its two bytes. Both
  are short runtime routines that act, like the port words, so every
  `FRAMES` reads the counter again. That is the fourth point of the
  proposal for the one address the handler writes; it will need saying
  again when reading memory once is built.
- **The counter's name and width were open** in 14.1. It is `FRAMES`, a
  cell, wrapping after about 22 minutes.
- **`LINES`** multiplies by the machine's T-states per scan line, 224 or
  228, and folds to a constant where its count is one.
- **The harness raises the interrupt** each time a frame of the machine
  has passed, and reads time from the emulator's own count, so the stamps
  on port writes are exact. A loop that waits for each frame writes its
  border the same time after each interrupt, give or take the four
  T-states a halted processor steps in; the test allows exactly that.
- **Not checked:** the Scorpion's frame is taken to be the 48K's, 69 888
  T-states of 224 a line. Contended memory is still not counted.
- **Not built:** `PAUSE`. It has to take exactly its T-states, so the
  code around it must not grow by the saving of registers that every
  call brings today. It needs a routine that can say it keeps all
  registers, which is also the third speed item, "calls that say what
  they destroy". An `INTERRUPT` word that replaces the handler is not
  built either.

**After milestone 7: `PAUSE`.** Decided 2026-12-05 from the proposal in
14.1, which this completes: its stripes compile as written.

- **`n PAUSE` takes exactly n T-states** and changes no register or flag.
  Short even counts are `NOP`s and jumps to the next instruction. Odd
  counts need the 7 T-states of a compare, which changes the flags, so AF
  is saved round it. Long counts go round a loop in B, or two nested
  loops, with AF and BC saved. Fourteen counts have no such code: 1, 2,
  3, 5, 6, 7, 9, 11, 13, 15, 17, 19, 23 and 27. Every count from 1 to 400
  and several up to two million are timed in the emulator.
- **The count has to be known when compiling.** This was open in 14.1; a
  count that is not is an error, and so is one with no code. A count is a
  cell, so the longest pause is 65 535 T-states, a little under a frame.
- **Nothing around the pause changes.** A routine can say that it keeps
  everything, and a call to one puts no value out of its way: nothing is
  parked on the stack and no register is saved. `PAUSE` and `SYNC` are
  such routines. The time between two port writes with a pause between
  them is the time without it plus the pause, to the T-state, at every
  level. This is the first part of "calls that say what they destroy";
  the arithmetic routines still count as destroying everything.
- **Each length is a routine of its own,** always written where it is
  used, with labels of its own. The peephole pass keeps a jump to the
  next instruction whose label says it is there to take time.
- **The stripes.** The program of 14.1 is 104 bytes. In the harness its
  eight border writes fall 8 591 T-states apart, the 8 512 of
  `38 LINES PAUSE` and 79 for the loop and the write, starting about 165
  after the frame interrupt, at the same points of every frame give or
  take the four T-states of a halted processor.
- **The words for the machine are not reserved.** `P!`, `P@`, `SYNC`,
  `FRAMES`, `LINES` and `PAUSE` are looked up after a program's own
  names. The Tetris example, written before `LINES` and `PAUSE` existed,
  has a variable `lines` and a vector `pause`; with `LINES` a word it
  stopped compiling on `main`, and it compiles again unchanged. A core
  word such as `DUP` cannot be defined again, which the next record adds.
- **What can move the bands.** Contended memory and a real machine's
  border timing, neither of which is modelled. The tuner could also have
  written out or doubled the loop around a pause; the next record stops
  that.

**After milestone 7: traps closed.** Each of these passed in silence.

- **A core word cannot be defined again.** `: dup … ;` compiled and was
  never used, since a core word is found before any definition. It is now
  an error, for words, data, vectors and constants alike. The six words
  for the machine stay open to a program's own use of their names.
- **`LINES` does not wrap in silence.** It stays an operation of its own
  until the multiplications are expanded, and a count known by then that
  comes to more than a cell holds is an error. `300 LINES PAUSE` used to
  pause 1 664 T-states.
- **A loop round a `PAUSE` keeps its shape.** It is never written out or
  doubled, so every pass takes the same time. This was open in 14.1.
- **A routine names the registers its arguments arrive in.** The port
  routines take the port in BC, where `OUT (C),A` and `IN A,(C)` need it,
  so nothing is moved from pair to pair: 36 T-states from one write to
  the next where it was 44. The value still travels through HL; A as a
  place for an argument would make it 29.
- **`main` failed its own example test** between the merge of the frame
  words and this: the Tetris example names a variable `lines`. Looking
  the machine words up after a program's own names repaired it.
- **Checked against sources:** a 48K frame is 69 888 T-states of 224 a
  line and a 128K frame 70 908 of 228. For the Scorpion the sources
  disagree: one gives 312 lines of 224, as here, another gives it the
  Pentagon's 320 lines and 71 680. It stays 69 888 and unconfirmed.
- **Still not done:** no snapshot has been loaded in an emulator that
  draws the border, and contended memory is not modelled. `PAUSE` of a
  count read at run time stays an error, and fourteen small counts stay
  impossible, because no instructions that change nothing add up to them.

**After milestone 7: a word says whether it is inlined.**

- **`; NOINLINE` and `; INLINE`,** the attributes of 4.8. A `NOINLINE`
  word is compiled once and every use of it is a call, at every level; the
  words it uses are still inlined into it. `INLINE` takes a word out of
  the ones `-Os` keeps calls for size, and out of the ones moved to a page.
  Neither changes what happens to a word that says nothing. Any attribute
  may be fused to the semicolon, `;NOINLINE` or `;BANK 1`.
- **What is refused:** both on one word; `INLINE` on a word that calls
  itself, or beside `BANK` or `WINDOW`, whose words are calls by their
  nature; `NOINLINE` on a word passing more than three values one way,
  the limit of every call.
- **The examples kept words calls with vectors,** eighteen in the Tetris
  and 62 in Mined Out, each with a `do-` word and a line in `wire`. They
  say `; noinline` now. The Tetris went from 7 601 bytes to 7 420 and
  Mined Out from 20 039 to 19 418, with builds as long as before.
- **Not done: a default that needs no attribute.** Mined Out without its
  vectors and without `NOINLINE` did not build in ten minutes, at `-Os`
  either, because a word used once is inlined however large it is. A rule
  that also keeps a word of more than 128 instructions used once, and one
  of more than 16 used several times, built it in 37 seconds and 27 249
  bytes; the same rule with 64 for 128 took 121 seconds. Neither is as
  small as the hand-marked 19 418, and the times do not fall evenly as the
  limits do, since every word that cannot be given registers starts the
  optimiser again.

**After milestone 7: values.**

- **`n VALUE name`, `TO name` and `+TO name`.** A value is a cell of data
  whose name leaves what it holds. It is lowered to the load and store a
  variable gets from `@` and `!`, so nothing downstream knows of it and
  the code is the same byte for byte: Mined Out and the plasma compile to
  identical images with their variables turned into values.
- **Why:** Mined Out wrote `@`, `!` or `+!` 346 times and the Tetris
  185; they write them 11 and 4 times now. 39 of Mined Out's 40
  variables became values and all 35 of the Tetris's, and the `+!` each
  example defined for itself is gone. What stays a `VARIABLE` is what is
  read a byte at a time or through its address.
- **An input of the same name wins,** as it does over any word, and `TO`
  then refuses the name instead of storing in the global.
- **A number that starts a `CONSTANT` or a `VALUE` ends the `CREATE`
  before it.** `create t 1 c,` followed by `5 constant five` used to be
  an error about `ALLOT`, since the 5 was read as more of `t`.
- **Not done:** a value of one byte, and a value's address.

**After milestone 7: a loop that counts up, with a name for its index.**

- **`first count FOR name … NEXT`, and `BY n` after the name.** It takes
  where to start and how many passes to make, as `WALK` does, and not a
  limit, so there is no question of whether the limit is included or of a
  step that jumps over it. The name is a word inside the body. Two loops
  give two names, which is what `J` was for.
- **It replaces the `DO … LOOP` of 4.6** and the step variant of `WALK`.
  `BY` takes a number or a constant; a step read at run time is not there.
- **Two ways to lower it.** Where the start and the count are numbers or
  constants, the index is worked out from the count at each use, `last −
  left × step`, which is what one writes by hand with `TIMES` and `I`;
  only the count lives through the body. Otherwise the index is carried
  beside the count and stepped, as `WALK` carries its address, and a `FOR`
  over bytes compiles to the code of a `WALK`.
- **Why two:** with the index always carried, thirteen loops of Mined Out
  rewritten from `TIMES` cost 394 bytes, since their bodies are calls and
  a second value had to be kept across each. With the index worked out
  the program is 8 bytes larger than before, 19 426. The Tetris, whose
  seven rewritten loops mostly have a count read at run time, went from
  7 420 bytes to 7 510.
- **Not done:** choosing between the two ways after inlining, when more
  ranges are known and it is clear whether the body has calls. `LEAVE`.

**After milestone 7: tables with an end.**

- **`BYTES: name n n … ;` and `CELLS: name n n … ;`** lay out what
  `CREATE name n C, n C, …` does, without a word after every number. The
  three examples had 1 266 of those. A byte must be from −128 to 255,
  where `C,` keeps the low byte of anything.
- **The `;` is the point.** `CREATE` has no end, so what it holds ran on
  into a number on the next line. That is closed for a number followed by
  `CONSTANT` or `VALUE`; a block cannot run on at all.
- **Across the four changes** the sources went from 2 898 words to 2 521
  for the Tetris, 5 962 to 4 839 for Mined Out and 1 905 to 1 234 for
  the plasma, comments not counted.

**After milestone 7: a string where it is used.**

- **`Z" text"` inside a definition** leaves the address of the characters
  and their zero byte. It is data without a name a program could type, one
  piece for each different text, resident, and dropped with the words
  that use it when `main` cannot reach them.
- **Why:** Mined Out named 48 strings to use 44 of them once, eighty lines
  away, and the Tetris eight. `z" GAME OVER" 12 10 text` says what is
  shown where it is shown. The compiled programs are the same size.
- **Not done:** `."`, which needs a word that prints, and that is the text
  library of 4.10; a string placed in the page of the word that uses it.

**After milestone 7: files and modules.**

- **`INCLUDE file`** reads a file where it stands, outside definitions
  and modules. It is looked for beside the file that says `INCLUDE`, then
  in `lib/` beside the compiler. A file is read
  once, by its resolved path, so libraries can include what they need and
  files may include each other. An error carries the name of the included
  file it is in; the command line prints that name in place of the
  source's.
- **`MODULE name … END`** names what it defines `name.word` and makes the
  plain word mean the module's own inside it. It is done by name alone:
  the parser renames the definitions, and lowering looks a name up as an
  index or input, then in the word's module, then outside. Nothing after
  lowering knows of modules, and the map shows `data:music.song-step`.
- **Private means qualified, not hidden.** A program can read
  `text.column` or store in `music.frames-played` when it has to, and a
  test can find them. `PUBLIC: a b ;` keeps names plain for the words a
  library offers. An unknown word that a module has is reported with the
  name that reaches it.
- **Attributes after `END`,** as 4.8 has it, go to each `:` word of the
  module that says nothing itself on placement or on inlining. Constants
  are left out, since a constant in a page would become a call.
- **The plasma's music is a module in `music.zf`.** The program is the
  same 2 221 bytes.
- **The library has its first two files,** each one module named after
  its file. `screen.zf` is what the Tetris and Mined Out both had: where
  a cell's pixels and colour are, the ROM font, and copying a shape into
  a cell. `ay.zf` is the AY driver the plasma's music was written on.
  The three examples include them in place of their own copies. Mined
  Out and the plasma compile to the sizes they had, 19 426 and 2 221
  bytes; the Tetris, which now passes row before column, is 7 519 where
  it was 7 510. A test compiles every library file,
  checks that including one costs a program nothing, and that every name
  in it is in its module.
- **Not done:** modules inside modules; a module's `BANK` moving its
  data; a way to rename what a library makes public when two libraries
  clash; `INCLUDE` of a file name with a space in it.

**After milestone 7: the keyboard and the beeper in the library, and
checks on every push.**

- **`lib/io.zf`** is port #FE: the eight half rows by name, `io.keys`
  for the keys of a row, `io.pressed` for the character of a key held,
  and `io.border`. It is the keyboard code of Mined Out and of the
  plasma. `io.pressed` gives 13 for ENTER and 32 for SPACE, which Mined
  Out's own table left at 0; a shift alone is still no key.
- **`lib/sound.zf`** is Mined Out's beeper: `sound.beep`, `sound.tone`
  and `sound.flip`. Border and speaker share a port, so the border
  colour and the speaker bit are values of `io` and `sound` includes it.
- **The beeper depends on how its loop compiles.** A test plays ten
  pitches at each level and measures frequency and length from the
  writes to the port. At `-O2` and `-O3` every note is within 3% and the
  length within 8%; at `-Os` a half wave is 27 T-states longer, and the
  top notes are up to 4% flat. A `CODE` word would end this.
- **The examples:** Mined Out is the same 19 426 bytes with the three
  library files in place of its own words; the plasma is 2 227 where it
  was 2 221, since `io.keys` clears the three bits no key has.
- **`.github/workflows/ci.yml`** runs the whole suite with the examples
  played in full on every pull request and push to `main`, then builds
  the wheel and compiles the three examples and keeps them as an
  artifact. A push to `main` also publishes them as a release named
  after the version in `pyproject.toml`, the examples as `.sna` snapshots
  beside the wheel, when that version has none yet; a new release is a
  new version there. `test_published_snapshots.py`
  builds the three `.sna` files through the command line, starts each as
  a loader does and looks for the title, the walls or the screen flips.
  Ruff is not run
  there: `main` has 57 findings of its own to clear first.

**After milestone 7: the examples read again for names and small words.**

- **`MIN`, `MAX`, `CELLS` and `CELL+` are in the prelude,** because the
  examples wanted them: `top-level min`, `k cells kicks + @`.
- **The Tetris** has no word of more than a few lines left that does two
  things. The walk over a piece's four blocks is a `FOR` with the block
  named, where it juggled an offset on the stack; `note-column` is four
  words; `lock`, `spawn`, `reset` and `game-over` are a line each. It plays
  the same reference game and is 7 547 bytes where it was 7 462. The
  game takes 228.6 million T-states where it took 211.1 million: the
  machine's thinking is 8% slower for it.
- **Mined Out** names its colours, rows, sizes, levels, keys and the
  numbers of its rules, and its longest words are cut into scenes made of
  their own lines: `die` is `explode`, `mark-the-spot` and `ask-again`;
  `win` has `worm-crawls-out`, `celebrate`, `pay-the-rescue` and
  `well-done-page`. Naming the numbers changed no compiled byte; after the
  cuts the program is still 19 426 bytes and still matches the original at
  every key.
- **What Mined Out keeps as numbers:** some 420 of them, which is most.
  They are where each thing is printed, how many cells it takes, how long
  each wait is, and the notes and the arithmetic of each flourish: the
  listing's own `PRINT AT 21,19` and `BEEP .002,35`, ported line for
  line. A name for each would say little more than the number. Tables of
  scenes would be the way to lift them out, and that is another program.
- **The plasma** was in small words already; `wrapped`, `colour` and
  `as-paper` replace `mod32`, the body of `plasma-attr` and `3lshift`.

**After milestone 7: what Mined Out says is data.**

- **A message is a table:** row, column, paper, ink, style and text, under
  a name. `say` prints one. The 35 texts that were printed with a position
  and colours of their own in the middle of a word are 35 tables now, and
  the word says `msg-gap-closed say`.
- **It was done by a script** over the source, so no text was typed again,
  and the port still matches the original at every key. The program is
  18 796 bytes where it was 19 426: a message costs a call where it cost
  the code to place, colour and print it.
- **What is left:** some 390 numbers inside definitions. They are where
  pictures are put, counts of cells, lengths of waits and the arithmetic
  of the flourishes. The flourishes are loops, not lists, and the tests
  do not hear them: hurried runs are silent. Turning them into tables of
  notes wants a test that listens first.
**After milestone 7: a test that listens to Mined Out.**

- **The silent beeper counts.** In a hurried run `beep` plays nothing; it
  now counts the beeps asked for and keeps a sum over their lengths and
  pitches in order. `tests/mined_out/beeps.json` holds both after every
  key of the two recorded runs, 2 718 beeps in one and 1 564 in the
  other, written from the port while its flourishes were still the
  listing's lines. A pitch changed by one semitone fails the test at the
  key after which it sounds.
- **Nine flourishes have names:** `count-in`, `alarm`, `closing-knell`,
  `opening-trill`, `bonus-rise`, `escape-rise`, `escape-chord`,
  `chosen-chime`, `long-rise`. Each was a loop on a line of its own inside
  a longer word. `blip` is the two thousandths of a second most notes
  last. The beeps are the same and so are the screens.
- **Still numbers:** the notes and waits inside those words, and where
  pictures are put. A flourish is a formula over a counter, so a table of
  its notes would be longer and say less; its name is what was missing.

**After milestone 7: text.**

- **`lib/text.zf`** is the text output of 4.10: `AT EMIT TYPE CR SPACE
  SPACES . U. CLS INK PAPER`, public, on a grid of 32 by 24 drawn straight
  into screen memory, with a colour byte, a font pointer and a screen
  base that a program can set (`text.attr`, `text.font`, `text.base`).
  A full row goes on at the next and the last at the top.
- **`." text"`** in a definition leaves the text's address and calls the
  word `TYPE`: the library's when `text.zf` is included, the program's own
  when it defines one. With neither it is an error that names the file to
  include.
- **Tested by reading the screen back.** The tests give the library a
  font in which every row of a character is the character's code, so
  what was printed where can be read from screen memory.
- **Not done:** `S"` with a length, `AT` is row then column as on the
  Spectrum and not Forth's `AT-XY`, numbers are not printed to a width,
  and no example uses the library yet: the Tetris and Mined Out print
  with words of their own.

**After milestone 7: what the examples' machine code showed.** The three
published snapshots were listed with the compiler's own labels and run in
the emulator with every instruction counted. What stood out was fixed in
the compiler; the sources of the examples were left as they were, but for
two numbers the new code moved.

| | Bytes before | Now | T-states before | Now |
|---|---:|---:|---:|---:|
| Tetris, its reference game | 7 547 | 6 563 | 228.6 million | 201.9 million |
| Mined Out, the nine recorded levels | 18 904 | 16 575 | 37 868 942 | 34 847 351 |
| Plasma, flip to flip | 2 227 | 2 105 | 321 883 | 321 314 |
| The fifteen kernels | 2 048 | 2 029 | 1 197 551 | 1 181 340 |

The kernels stand at 0.905× of x80cc; k_bits, k_sort, k_string and
k_columns moved and none is slower.

- **Slots ride the stack only round a call that can come back.** Every
  word but `main` pushed each of its static slots before every call and
  popped it after, 10 bytes and 91 T-states a slot, also round a
  multiplication or a port. No word of the Tetris or of Mined Out can be
  entered again while it runs, and they paid for it 67 and 207 times. The
  optimiser now marks each word with the callees through which it can be
  reached again, from the calls and from every word some `IS` may have
  put behind a vector; a runtime routine calls no word. A word nobody has
  marked still saves round every call.
- **A call followed by `RET` is a jump.** The callee's return serves for
  both, 17 T-states and a byte less. A jump to a word of the same page
  goes straight to it as a call does.
- **A pair shifted by eight places has its byte moved.** `256 u/` was 16
  instructions and `256 *` eight; each is two now, with what is left of a
  longer shift done on the one byte. Where the shift began in A and went
  on in HL, A goes into H, masked if the shifts in A dropped bits.
- **What a pair still holds is not loaded again.** A cell just stored or
  loaded, and a constant, are known while control runs straight on and no
  store can have changed the cell; another pair that wants the cell gets a
  copy. `POP` gives a pair what the matching `PUSH` held. The frame
  counter is always read, since the interrupt changes it.
- **A constant goes where it is wanted.** `LD HL,7 / LD A,L` before a port
  write is `LD A,7`. With the port still in BC from the write before, two
  writes are 19 T-states apart where they were 36, and 29 when the port
  changes. `IN A,(C)` and `OUT (C),A` say which registers they read and
  write; they counted as reading everything, which kept alive the answer
  of a port read that nobody wanted.
- **Flags.** `CP 0` before a jump on zero is `OR A`. Arithmetic that
  leaves A as it was, the `XOR 0` of `0=` and the `OR 0` on the high byte
  of a cell among them, goes when its flags go unread and is `OR A` when
  they are read. Two masks in a row are one. After `SBC HL` the pair is
  not tested again with `LD A,H / OR L`.
- **A pause stays exact.** All of this is checked against the pause
  tests: what is known of the pairs and of the flags holds through a
  pause, which changes neither, and its `CP 0` is never touched, being
  there for its 7 T-states.
- **What the faster code moved.** The beeper's half wave is 196 T-states
  where it was 310, so both tables of `lib/sound.zf` were worked out
  again, by the rule that gave the old ones; at `-Os` the notes above the
  treble stave are now up to 6% flat. The Tetris's tick of port reads
  needs 1 568 passes for a frame where it needed 1 280.
- **Not done:** `JR`, `DJNZ` and `RET cc`, which take one time when they
  jump and another when they do not, where the instruction table gives
  each instruction one; the Tetris has 208 jumps in reach of `JR` and
  Mined Out 308. Loads and stores of a cell through BC and DE where HL
  would be a byte and 4 T-states less (311 and 359 places). `UM*` by a
  constant below 256 still runs sixteen steps, which is 8% of Mined Out's
  time. A count kept in BC is still pushed round every port access.

**After milestone 7: the examples, written again where their code showed
how.** With the compiler changed as the record before this one says, the
sources were gone over for what no compiler would find.

| | Bytes before | Now | Before | Now |
|---|---:|---:|---|---|
| Plasma | 2 105 | 2 175 | 321 314 T-states a picture | 38 000, and a picture every frame |
| Mined Out | 16 575 | 16 521 | 34 847 351 T-states for the recorded nine levels | 32 803 390 |
| Tetris | 6 563 | 6 450 | a tick of 1 568 port reads | a tick that waits for the frame |

- **The plasma works out half of every cell once a picture.** A cell is
  `wave[row] xor wave[col]`, shifted and made bright, and both of those
  go through the XOR. The columns' half is 32 bytes filled before the
  rows, and a row is its own half XORed into each of them: `LD A,(HL) /
  XOR B / LD (DE),A` and two steps. The old loop looked the table up
  twice a cell and worked the cell's address out from the row and the
  column, 410 T-states a cell with everything it kept in memory.
- **The plasma waits for the frame.** A picture is drawn in half a frame,
  so `SYNC` before the flip gives fifty pictures a second, the screens
  change between two frames of the television, and the music is played
  right after the wait, 421 to 728 T-states after its interrupt where it
  was up to 14 870.
- **Mined Out keeps one cell for where it prints.** Row and column were
  two values, read twice each for every character and put together
  again with shifts. `cursor` is `row columns * col +`: the colour is at
  `cursor` in the colours, the pixels need its high byte shifted and its
  low byte as it is, and the next cell is `1 +to cursor`, with no test
  for the end of a row.
- **The Tetris's tick is `SYNC`.** It was a loop of port reads from before
  there was an interrupt handler, counted out to last a frame as the
  compiler built it that day; the record before this one had to count it
  out again. Its test now asks that ticks end with the frame at every
  level. `beside?` finds a column outside the field with one unsigned
  comparison.
- **Found on the way and not fixed:** `EXIT` inside a loop is refused in
  a word with named inputs. `: find ( wanted -- flag ) 3 times i wanted =
  if -1 exit then next 0 ;` says "'find' leaves 1 value beneath its
  results", because inside the loop the inputs are the loop's own
  parameters and no longer the values `EXIT` looks for. Without names the
  same word compiles. It keeps a walk over a piece's blocks from leaving
  at the first one that does not fit.

**After milestone 7: the games print with the text library.**

- **`text.ink` and `text.paper` are not plain names any more.** Both games
  have an `ink` or a `paper` of their own, which is what a library's
  public names must not take. The standard words stay plain: `AT EMIT
  TYPE CR SPACE SPACES . U. CLS`.
- **The library's cursor is one number,** row times 32 and the column,
  which is the cell's place among the colours and all but the cell's
  place among the pixels. Mined Out was given that cursor while this was
  being written, and it went into the library with the game's printing.
  `text.row` and `text.col` are worked out from it.
- **Mined Out** has no cursor, colour byte, `at`, `type`, `spaces` or
  number printing of its own left. Its pictures go where the library's
  cursor is, through `text.draw`, and its XOR drawing through
  `text.pixels-here`. Its own `cls` is `clear-screen`. It still matches
  the original at every key and beep, and is 16 634 bytes where it was
  16 521.
- **The Tetris** prints its labels and numbers with `at` and `type`, and
  `paint` sets `text.attr`. It plays the same reference game and is
  6 561 bytes where it was 6 450. The snapshot test now looks for the
  word SCORE beside the field, in the labels' cyan.
- **`at` and `spaces` are `NOINLINE` in the library,** as both games had
  them: either is used in a hundred places.

**After milestone 7: what the last two records left undone.** They ended
with four things not done or not fixed. All four are done now.

| | Bytes before | Now | T-states of work before | Now |
|---|---:|---:|---|---|
| Plasma | 2 175 | 2 146 | 37 400 a frame | the same |
| Mined Out | 16 634 | 16 466 | 34 308 884 for the recorded nine levels | 33 226 755 |
| Tetris | 6 561 | 6 412 | 184 578 203 for the reference game | 171 764 552 |
| The fifteen kernels | 2 029 | 1 974 | 1 181 340 | 1 163 912 |

The times are read from the emulator's clock with the waits for the frame
left out, before and now. Before is with the games printing through the
text library, which cost Mined Out 1.5 million T-states over the table
before the last record.

- **`EXIT` inside a loop of a word with named inputs.** Inside a loop the
  values carried round it are the loop's parameters, so an input lying
  beneath what `EXIT` leaves was not recognised as the input. Whether it
  is one is only known when the loop is closed and its parameters turn
  out to be what came in, so that is when the question is now asked. The
  Tetris's `fits` leaves at the first block that does not fit, which is
  12.6 million T-states less for the reference game and 29 bytes more.
- **`UM*` by a byte takes eight steps.** `runtime multiply by byte to
  double` shifts the byte out through A and adds the cell into a 24-bit
  sum. The expansion puts the larger operand first and takes the fastest
  routine both fit. Mined Out works a million T-states less over the
  recorded levels and is 73 bytes more.
- **`JR`, `DJNZ` and `RET cc`.** An instruction may have two times, the
  second for when it does not jump, and a relative operand the assembler
  works out and refuses when it is out of reach. `jumps.py` shortens a
  word's jumps when its code is otherwise final: every jump in reach at
  `-Os`; at `-O2` and `-O3` no jump back, since a taken `JR` is 2
  T-states slower, every conditional jump forward, which is 3 faster
  when it is not taken, and a jump that is nearly always taken only
  where the estimate of what it loses is within the level's
  `short_jump_loss`. `DEC B / JP NZ` becomes `DJNZ` wherever it reaches,
  and a jump whose target is a `RET` becomes the return. A jump to a
  timing label stays as it is, so a pause is still exact. The harness
  notes the T-states of every instruction as it runs, which is what the
  profile now adds up. The Tetris has 117 `JR`, 6 `DJNZ` and 5 `RET cc`;
  Mined Out 158, 5 and 23.
- **A conditional jump forward that is taken more often than not** loses
  by this: k_bits is 0.6% slower and k_sieve 0.5%, which puts k_sieve at
  1.05× of x80cc. The other kernels gain more than these lose.
- **Routines say which pairs they change,** by their code: the effects
  table is asked about every instruction of a routine. `P!` changes
  none, `P@` and `FRAMES` only HL, the multiplication of bytes HL, the
  divisions by a byte HL and DE; the compact spellings count in B, so
  the answer depends on the level. A call saves only the pairs that
  passing its arguments or the routine changes. The allocator leaves a
  value in a register through such a call instead of parking it on the
  stack, and binds it to the pairs the call leaves it. A word is placed
  that way first, and with everything parked as before only if holding
  leaves values in memory; then the cheaper code wins. k_muldiv: 134 921
  to 122 253 T-states. The plasma pushes 11 times where it pushed 22.
- **What it costs to build.** Placing a word a third way made the plasma
  take six seconds where it took four. The Tetris takes 172 where it
  took 169, because the ranges of a word's values are now worked out
  once for all the ways it is placed and not once for each.
- **The beeper, again.** Its half wave lost a `PUSH` and a `POP` and its
  jumps changed: 177 T-states with no delay and 172 and 41 a count with
  one, where it was 196 and 41. Both tables were worked out again. At
  `-Os` the relative jump back makes a count 43 T-states, so every note
  there is 5% flat.
- **Still not done:** loads and stores of a cell through BC and DE where
  HL would be a byte and 4 T-states less. A port number that stays the
  same round a loop is loaded into BC on every pass.

**After milestone 7: what came next.** The six entries that stood under
"What comes next" are worked through. The fifteen kernels:

| | T-states before | Now | Of x80cc before | Now | Bytes before | Now |
|---|---:|---:|---:|---:|---:|---:|
| k_columns | 142 134 | 135 498 | 0.93 | 0.89 | 170 | 164 |
| k_long | 21 507 | 12 704 | 0.40 | 0.24 | 225 | 198 |
| k_muldiv | 122 253 | 121 659 | 0.68 | 0.67 | 289 | 287 |
| k_sieve | 233 083 | 203 131 | 1.05 | 0.91 | 138 | 133 |
| k_sort | 146 544 | 118 884 | 0.95 | 0.77 | 244 | 316 |
| k_string | 70 114 | 69 906 | 0.94 | 0.94 | 121 | 113 |
| k_struct | 8 359 | 7 242 | 0.94 | 0.81 | 154 | 138 |
| The fifteen | 1 163 912 | 1 088 942 | 0.892 | 0.835 | 1 974 | 1 982 |

The other eight cost what they did. At `-Os` the suite is at 1.007× in
1 223 bytes, at `-O3` at 0.823× in 4 479.

- **Scaled induction variables** (`induction.py`). Every value of a loop
  is read as scale × variable + offset + one fixed addend. The values
  with one scale and one addend, such as the fields of record `i`, share
  a parameter stepped by scale × step, and each is that parameter moved
  on by its offset. A counted loop can now end on a value stepped by
  another amount than the counter's, when the count is known and the
  value does not come round again. k_struct written with
  `i 5 * points +` costs 7 370 where it cost 10 521, within 2% of the
  stepped port, which a test holds it to. The port itself went from
  8 359 to 7 630 because its loops now end on their pointers. In k_long the low cell of `i 1000 um*` is
  stepped by 1000: 21 507 to 14 114.
- **A value in a register on one path and in memory on another**
  (`slots.py`). The allocator still keeps a spilled value in memory for
  its whole life. What changed is where the loads and stores stand, and
  that is settled on the word's machine code, where it can be seen
  which pair still holds what. A load of a spill slot goes where the
  pair holds the slot's value however control arrived, and moves to the
  one way in that lost it where the others kept it. A store goes where
  the slot already holds the value or nothing loads it again, moves to
  the one way in that made a new value, and sinks past a conditional
  jump to the side that loads the slot. k_sieve neither stores nor
  loads its outer pointer on a pass that skips the inner loop: 233 083
  to 205 883. This does not make the allocator split a value's life: a
  pair it gave to something else on the cold path is still lost.
- **Cheaper spills.** A slot's two bytes are the operand of the load of
  it that runs most, `LD pair,nn` under the slot's label, 10 T-states
  where `LD HL,(nn)` takes 16 and `LD DE,(nn)` 20; the estimate sees it.
  A value stored at the bottom of a loop is not loaded by the test
  copied there, which is the first rule above. k_sort 146 544 to
  137 922, k_long 14 114 to 12 704. **Not done:** byte slots read
  through A. A spilled byte still takes a pair and a cell's slot.
- **Reading memory once** (`reuse.py`). A cell or byte that was fetched
  or stored is known until a store that may be to the same place, a
  call of a word, or a change of page. A fetch of it is then the value
  at hand, and a store of what it holds is dropped. Where the ways into
  a block bring different values the block takes the cell's value as a
  parameter, and a branch hands it over by way of a new block. Two
  places are told apart when they are one address moved by amounts that
  do not overlap, or lie inside two pieces of data. An operation on the
  same two values as one that always runs first is that one's result.
  Both are rewrites the tuner weighs, tried once no rewrite of a loop
  pays. The gain on the kernels is small, 296 T-states in k_sort,
  because the values then want registers: k_bits with `left` and `buf`
  held needs a fourth pair, and with either one alone the estimate is a
  quarter worse.
- **More loops in rounds** (`unrolling.py`). An odd count has its first
  pass written out and takes rounds after it. A count that is not known
  takes rounds of two counted from half of it, then the pass left over
  when its low bit is set. Either can instead keep the counter it has
  and test it every second pass, with the odd pass of an unknown count
  run first; the tuner is offered both. k_sort's inner loop tests its
  counter every second pass: 137 626 to 118 884, and 97 bytes more.
- **`0 PAUSE` marks a loop as timed by hand.** At `-O3` the beeper's
  delay loop, whose count is not known, was run two passes to a test and
  every note came out a fourth sharp. A loop with a `PAUSE` in it was
  already compiled as written; `0 PAUSE` is no code and now does the
  same. `TONE` says it in both its loops.
- **A page chosen at run time** (section 14.2). `n PAGED word` is the
  page read, the page changed, an ordinary call and the page changed
  back, so the word may be written into its caller. It needs the paging
  routine in resident memory whether or not any word has an entry.
  `pages.move` in the library copies between pages by way of 64 bytes
  of resident memory.
- **Racing settings** (`racing.py`). When `--tune FILE` first measures a
  program it builds and runs it as its level has it, then with words
  over 8 and over 24 instructions kept calls, with no test copied to a
  loop's bottom, and with no loop written out, each build tuned by its
  own counts. The fastest wins, the level as it is on a tie, and its
  settings go into FILE with the counts. `-Os` is not raced.
- **Uncontended pages first.** A machine names its contended pages, the
  odd ones for the 128K. Moved words fill pages 0, 4 and 6 before 1, 3
  and 7. The harness still counts no contention.
- **The stack's room from the call graph** (`stack.py`). The deepest the
  stack can get is read off the program's machine code: every way
  through the calls, what is pushed, two bytes a return address, the
  frame interrupt on top, and a call through a vector as the deepest
  word whose address is taken. Resident memory may end below that and a
  margin of 8 bytes. A word that reaches itself has no bound, and then
  the 256 bytes stand, as for k_fib. Thirteen kernels need 4 bytes and
  k_muldiv 10; the plasma needs 16 and Mined Out 30.
- **What it costs to build.** Every rewrite the tuner weighs is a word
  placed, and there are more of them: the plasma builds in 22 seconds
  where it took 7, Mined Out in 22 where it took 8, and the Tetris in
  about 340 where it took 190. The plasma is 2 136 bytes where it was
  2 146, Mined Out 16 274 where it was 16 466, the Tetris 6 217 where it
  was 6 412. Their T-states were not measured again; the tests that play
  them against their references pass.
- **Subwords** (`parser.py`). A `:` in the body of a definition starts a
  subword, which is read apart from the body and named `word.name`. A
  definition carries its scopes: itself if it has subwords, then each
  word it is written in. Lowering looks a name up in those from the
  nearest out, before the module. Nothing after the parser knows of
  them: a subword is a word with a longer name, inlined and placed as
  any other. A `;` left out before a definition is no longer seen where
  the next `:` stands: the open word takes the definitions after it for
  subwords, and is reported as not closed where the file or the module
  ends. The raytracer is a file for each module now, and each of its
  words is written in the word that alone uses it.
- **A halved constant is a constant** (`optimize.py`). `U2/` and `ROL8`
  of a constant are folded as the words of two inputs are. They were
  left for the program to do when it ran. The raytracer showed it: its
  square root tries eight squares, each a quarter of the one before, and
  halved its way to every one of them at every root. A root over all of
  16 bits takes 803 T-states where it took 1 378, and the raytracer 71.6
  million where it took 72.7. No kernel uses either word on a constant,
  so the baseline stands.
- **The other examples in files.** Tetris, Mined Out and the plasma are
  a file for each of their parts, as the raytracer is. What stood under
  a heading is a file that includes the files it uses. None is a module,
  so no word changed its name. Each word is written in the word of its
  own part that alone uses it; in Tetris a part is what stands under one
  of the plain headings inside a file. They build to the bytes they had:
  6 217, 16 274 and 2 136.

### What comes next

**Where the par gate stands.** The suite is at 0.835× of x80cc at `-O2`
and no kernel is over 0.98×. The tests enforce the two conditions of
section 2.2.

0. **Build time.** A build is two to three times as long as it was. The
   tuner places a word afresh for every rewrite it weighs. Rewrites of
   one loop could be weighed on that loop alone, and a placement could
   start from the last one.
1. **Splitting a value's life in the allocator.** The loads and stores
   of a spilled value are now on the paths that need them, but the
   allocator does not know that, and gives the pair away where it could
   have kept the value. It also cannot carry a byte in a single
   register round a loop beside three pairs, which is what k_bits wants
   for `left` and `buf`.
2. **Byte slots read through A,** left from "Cheaper spills".
3. **What section 14.2 left open.** Nothing checks an address handed to
   a `PAGED` word, nothing lays two pages out alike, and the 128K's
   second screen is not touched.
4. **Contention in the harness,** so that what the pages cost can be
   measured and not only avoided.
5. **The interrupt table and the stack.** The table lies 255 bytes
   below the window whatever the stack needs, and a 48K program's stack
   is not kept clear of its data.

Debts to clear along the way, none of them tied to a kernel:

- A word with more than three inputs or results still falls back to the
  slot-only generator.
- The carry between the cells of a double could ride the CPU flag where
  the two additions end up next to each other.
- Only a 48K snapshot has been loaded in a full Spectrum emulator, by
  hand (section 14.1). None for the 128K or the Scorpion has.
- The entry to a banked word could be shorter where the caller's page is
  known.
- Placement probes rebuild the whole program each time. Words whose
  status did not change could keep their code from the last probe.
- A counted loop that ends on a pointer still compares for equality
  through a register; the bytes of the limit could be operands there too.
- IX, IY and the alternate register set, once the cheaper spills show what
  pressure is left.
- Merging blocks and threading branches still rescan a word once per
  step, which is what is left of the slowness on large words.
- Loads and stores of a cell through BC and DE where HL would be a byte
  and 4 T-states less. A port number that stays the same round a loop is
  loaded into BC on every pass.
- Racing tries each setting alone. Two that only pay together are not
  found.

## 12. Risks and open points

- **Par is a target, not a promise.** x80cc beats SDCC by half again. The
  Z80-specific register allocator (milestones 2 to 4) decides whether zf80
  gets there. The full Z80 instruction set and self-modifying code are
  headroom x80cc does not use.
- **Emulator agreement is close but not complete.** x80cc's figures come
  from z88dk-ticks; zf80 measures with the `z80` package. They agree
  exactly on 14 kernels and differ by 120 cycles (0.2%) on k_long, cause
  unknown (section 2.3). Published code sizes have not been re-derived.
- **x80cc is closed and versioned.** The reference figures belong to
  0.11.0. The binary is free for non-commercial use, which covers its role
  here as a reference.
- **Scorpion paging details.** Port #1FFD bit 4 as the high bit of the
  page and hardware mode 10 with pages 3 to 18 in `.z80` come from the
  format specification and descriptions of the machine. Neither has been
  tried on an emulator of it.
- **Not yet specified:** string representation, the `WALK` step variant,
  dispatch-table syntax, and the exact prelude word list.
- **The name `zf80`** was checked with one web search only, not against
  PyPI.

## 13. Prior art

- [x80cc](https://github.com/CityAceE/x80cc/): the performance reference.
- [M4 FORTH](https://github.com/DW0RKiN/M4_FORTH): a Z80 Forth compiler
  built from M4 macros, substituting instruction sequences for words.
- [F8 and Succubus](https://spectrumcomputing.co.uk/forums/viewtopic.php?p=143807):
  a Forth cross-compiler that generates native Z80 code with inlining.
- [ace-forth](https://github.com/petrihakkinen/ace-forth): a Forth
  cross-compiler for the Jupiter Ace with a machine-code mode.
- [.z80 snapshot format](https://worldofspectrum.org/faq/reference/z80format.htm):
  the output format specification.

## 14. Proposals

Nothing in this section is agreed. Each proposal comes from writing a whole
program, which the kernels are not, and lists what that program needs and
the design does not yet settle. A proposal moves into the sections above
once it is decided.

### 14.1 `hello`: ports, time, and a `main` that does not end

Proposed 2026-12-05. The program is a line of text over colour stripes in
the border. It is the first candidate for the examples of section 10.

**What exists.** This version compiles today, to 206 bytes at `-O2`; it
was 139 when this was written, before long loops ran in rounds. It
reads the glyphs from the ROM font and paints its stripes into the
attribute area, because the border could not be reached when it was
written. It can be now, with `P!`, though not yet in time with the beam.

```forth
#4000 constant screen
#5800 constant attributes
#3D00 constant font
11 constant length

create message z" HELLO, ZF80"

: glyph ( char -- addr )      32 - 8 * font + ;
: colours ( n -- attr )       7 and  dup 8 *  swap 7 xor + ;
: row ( n -- addr )           32 * attributes + ;

: emit ( char column -- )
  column screen +  char glyph
  8 times  2dup c@ swap c!  1+  swap 256 + swap  next  2drop ;

: type ( addr len -- )        0  addr len walk  c@ over emit  1+  next  drop ;

: stripe ( n -- )             dup colours  swap row 32 walk  over swap c!  next  drop ;
: stripes ( -- )              24 times  i stripe  next ;

: main ( -- )                 stripes  message length type ;
```

Its snapshot was loaded by hand in a full Spectrum emulator and showed the
text and the 24 stripes. That is the first run of a zf80 snapshot outside
the test harness. The debt in section 11 can be struck once the emulator
and its version are written down here.

The border stayed as it was. Only a write to port #FE changes it, and the
colour has to be changed while the beam moves down the frame, so the
program must keep running and must keep time.

**What the border needs.** All of this compiles today.

```forth
8 constant bands
38 constant band-height

: border ( colour -- )    #FE p! ;
: band ( colour -- )      border  band-height lines pause ;
: stripes ( -- )          sync  bands times  i band  next ;

: main ( -- )             begin  stripes  again ;
```

Eight bands of 38 lines cover 304 of a frame's 312 lines. The rest is slack
for the loop itself, so `sync` always finds the frame it expects.

**Decided 2026-12-05 and built:** `P!` and `P@`, the port as a cell with
all sixteen bits on the bus, port access as an effect no pass touches, and
a `main` that loops for ever with a harness that can run it for a number
of T-states. Section 11 records how.

**Decided 2026-12-05 and built:** the interrupt handler with its frame
counter, `SYNC`, `FRAMES`, `LINES` and `PAUSE`. Section 11 records how.
The program above compiles as written.

**Still proposed.**

1. **Memory the interrupt handler writes is read afresh every time.**
   True of `FRAMES` today, since it is a routine that acts. It becomes a
   rule to keep once "Reading memory once" (section 11, what comes next)
   exists and a program can replace the handler: an address the handler
   may write is never reused, and a handler that stores through a
   computed address makes every reuse unsafe.

**Open.**

- Whether the platform table of section 3 may say that #FE ignores the
  upper half of the port, which would let `OUT (n),A` and `IN A,(n)`
  save the load of BC there.
- The order of `AT`: row then column as in BASIC's `PRINT AT`, or column
  then row as in standard Forth's `AT-XY`.
- `emit` and `type` above take the names the library of 4.10 will want.
  The example is rewritten on the library once text output exists.

**What is left of the example** is to see it on a machine: the snapshot
loaded in an emulator that draws the border, which is where contended
memory and the border's own timing show.

### 14.2 A page chosen at run time, and data moved between pages

Built 2026-12-07 as proposed below, both steps; the record is in section
11 under "what came next". The three points under "Open" are still open:
an address handed to a `PAGED` word is not checked, and the test of
`PAGED` gets two pages laid out alike by putting nothing but one piece
of data in each.

Proposed 2026-12-05. It is what is left of the proposal that gave
`WINDOW n`, which was decided the same day and is recorded in section 11.

**What exists.** Data in page n can be named by a word with `BANK n` or
`WINDOW n`. The page is a constant in both, and the compiler changes
pages for every call that needs it.

**What that cannot do.**

- One routine for data in several pages: level 1 in page 1 and level 2 in
  page 3 need the same drawing word twice, once for each page.
- Copying from one page to another. Only one page is in the window.

**Proposed.**

1. **`n PAGED word`,** to call `word` with page n in the window, n being
   any value. It compiles to what an entry does, with the page taken from
   a register. `word` must have no page of its own and must not name
   banked data, since the compiler does not know which page it will see.
   It reaches the data through an address it is given.
2. **Copying between pages goes through resident memory,** with a library
   word that moves a block by way of a buffer. No second window.

**Open.**

- Whether an address of banked data passed to a word that runs with
  another page should be an error where the compiler can see it, which is
  only when the name is written right at the call.
- How `PAGED` words agree on where the data is. Two pages laid out alike
  give the same addresses only if the compiler is told to lay them out
  alike.
- The 128K's second screen is page 7 shown by bit 3 of #7FFD. It is the
  same port and another mechanism, and belongs with the screen library.

**Order of work,** test-first.

1. `PAGED`, tested on one resident word run against two pages.
2. The block move between pages.
