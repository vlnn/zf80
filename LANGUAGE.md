# The zf80 language

This is the language as the compiler accepts it today. What is planned but
not built yet is listed at the end; the reasoning behind the language is in
[DESIGN.md](DESIGN.md), section 4.

Every example below is compiled and run by the test suite, and its last line
says what `main` leaves; an example for a machine with paged memory names
the machine in a line above that. Every word the compiler knows appears in the word
reference, and every error in the rejection list is quoted exactly; tests
check both.

## Coming from standard Forth

- **The data stack exists only at compile time.** Every word has a fixed
  stack effect and the compiler turns stack positions into registers.
  Nothing can depend on a depth known only at run time.
- **Nothing of the language runs on the Z80.** There is no interpreter, no
  dictionary and no `IMMEDIATE`. The program is compiled whole on the host.
- **Definition order does not matter.** The whole program is read first. A
  word can use words defined later, and itself.
- **`main` is the program.** It takes no inputs. Words it cannot reach are
  dropped.
- **Words are case-insensitive.** `DUP`, `Dup` and `dup` are one word.
- **`#` means hex.** `#4000` is 16384, as addresses are written on the
  Spectrum. Standard Forth's `$4000` is read the same; its `#` for decimal
  is not there, and there is no `BASE`.
- **There is no return stack to play with.** `>R`, `R>` and `R@` do not
  exist. Name a word's inputs in its signature and use the names.
- **`n TIMES … NEXT` is the counted loop.** `I` counts down, from n−1 to 0.
  There is no `J`.
- **`addr n WALK … NEXT`** hands its body the address of each of n bytes
  in turn, lowest first. The body must consume it.
- **`first count FOR name … NEXT`** counts up from `first` and gives its
  index a name, so a loop inside it can read both. It stands where `DO …
  LOOP`, `I` and `J` would.
- **A flag is zero or not zero.** Comparisons leave −1 for true. `IF` takes
  any non-zero value as true.
- **Signed and unsigned are chosen by the word.** `<` compares signed and
  `U<` unsigned.
  `/MOD`, `/` and `MOD` are signed and truncate toward zero, as C does.
  `U/MOD`, `U/` and `UMOD` are unsigned.
- **A double is two cells,** low cell beneath high cell, as in standard
  Forth.
- **There are no runtime checks.** Division by zero returns something, and
  nothing detects stack or bounds errors.

## Program structure

A program is a list of definitions, data and constants, in any order. It
can be spread over files with `INCLUDE` and grouped into modules.

```forth
10 constant size
create buf size allot

: fill ( addr len val -- )     addr len walk  val swap c!  next ;
: sum  ( addr len -- total )   0  addr len walk  c@ +  next ;

: main ( -- total )            buf size 7 fill  buf size sum ;
\ main leaves 70
```

- `\` starts a comment that runs to the end of the line. `( … )` is a
  comment inside a body; right after a word's name it is the signature.
- Literals are decimal (`-5`, `1000`), hexadecimal (`#FF`, so `#4000` is
  16384), binary (`%1010`) or a character (`'A'`). A literal must fit 16
  bits. `$FF` is read as `#FF` is.
- A cell is 16 bits and arithmetic wraps. A byte is read with `C@` and
  written with `C!`.

## Signatures and named inputs

The stack comment after a word's name is its signature, and the compiler
checks it.

- The names before `--` are the inputs. They start on the stack, and each
  name also pushes its value wherever it is written.
- When the word ends, the top values are its results, as many as there are
  names after `--`. Beneath them only the original inputs may remain,
  untouched; they are discarded.
- A word that never uses an input's name must consume all of its inputs
  from the stack, as in classic Forth.
- The names after `--` are documentation.
- A signature is optional, except on a word that calls itself. Without one
  the inputs are whatever the body takes from an empty stack.

```forth
: clamp ( v lo hi -- c )   v lo < if  lo exit  then  v hi > if  hi exit  then  v ;

: main ( -- a b c )        5 0 9 clamp  -3 0 9 clamp  12 0 9 clamp ;
\ main leaves 5 0 9
```

Small words cost nothing: every call is inlined unless the word calls
itself. A word that calls itself keeps a real call, needs a signature, and
can take and leave at most three values.

```forth
: fib ( n -- f )   dup 2 < if exit then  dup 1- fib  swap 2 - fib  + ;

: main ( -- f )    10 fib ;
\ main leaves 55
```

`NOINLINE` after a definition keeps any other word a call as well: its code
is there once, and each use costs a `CALL` and a `RET`, 27 T-states. Like
a word that calls itself it can take and leave at most three values. It is
for a large word used in several places, and for keeping a long program
from becoming one very long `main`, which takes the compiler much longer
to build. `INLINE` says the opposite: the word is written into every
caller, even where `-Os` would keep it a call because it is more than
eight instructions long and used more than once. An attribute may be
written against the semicolon: `;noinline` is `; noinline`.

```forth
: mix ( a b -- c )   a b + a xor b and a or ; noinline

: main ( -- c d )    1 2 mix  3 4 mix ;
\ main leaves 3 7
```

## Word reference

### Stack

| Word | Effect | |
|---|---|---|
| `DUP` | `( a -- a a )` | |
| `DROP` | `( a -- )` | |
| `SWAP` | `( a b -- b a )` | |
| `OVER` | `( a b -- a b a )` | |
| `ROT` | `( a b c -- b c a )` | |
| `NIP` | `( a b -- b )` | |
| `TUCK` | `( a b -- b a b )` | |
| `2DUP` | `( a b -- a b a b )` | |
| `2DROP` | `( a b -- )` | |
| `2SWAP` | `( a b c d -- c d a b )` | |
| `2OVER` | `( a b c d -- a b c d a b )` | |

Stack words generate no code. They only say which value is meant.

### Arithmetic and logic

| Word | Effect | |
|---|---|---|
| `+` `-` | `( a b -- c )` | wraps at 16 bits |
| `*` | `( a b -- c )` | low 16 bits of the product |
| `1+` `1-` | `( n -- n )` | |
| `2*` | `( n -- n )` | |
| `U2/` | `( u -- u )` | shifts right, zero from the left |
| `NEGATE` | `( n -- n )` | |
| `ABS` | `( n -- u )` | |
| `MIN` `MAX` | `( a b -- c )` | the lesser and the greater, signed |
| `AND` `OR` `XOR` | `( a b -- c )` | bit by bit |
| `ROL8` | `( b -- b )` | rotates the low byte left by one; result is a byte |
| `U/MOD` | `( a b -- remainder quotient )` | unsigned |
| `U/` | `( a b -- quotient )` | unsigned |
| `UMOD` | `( a b -- remainder )` | unsigned |
| `/MOD` | `( a b -- remainder quotient )` | signed, truncates toward zero |
| `/` | `( a b -- quotient )` | signed |
| `MOD` | `( a b -- remainder )` | signed, takes the dividend's sign |

```forth
: gcd ( a b -- g )   begin  dup while  tuck umod  repeat  drop ;

: main ( -- g r q )  1071 462 gcd  -7 2 /mod ;
\ main leaves 21 -1 -3
```

How multiplication and division compile:

- Constants fold at compile time.
- A constant multiplier becomes shifts and adds. A power of two as divisor
  becomes a shift, or a mask for the remainder.
- Everything else calls a routine that is part of the program only if
  something calls it. The compiler picks the fastest routine the possible
  values allow: bytes multiply and divide in 8 steps instead of 16, and a
  divisor known to be at most 128 skips an overflow test. A value is known
  to be small when it comes from `C@`, a mask, a constant, a loop count or
  arithmetic on such values.

### Comparison

| Word | Effect | |
|---|---|---|
| `=` | `( a b -- flag )` | |
| `<` `>` | `( a b -- flag )` | signed |
| `U<` | `( a b -- flag )` | unsigned; the one to use on addresses |
| `0=` | `( n -- flag )` | |

### Memory

| Word | Effect | |
|---|---|---|
| `@` | `( addr -- n )` | reads a cell, low byte first |
| `!` | `( n addr -- )` | writes a cell |
| `C@` | `( addr -- b )` | reads a byte |
| `C!` | `( b addr -- )` | writes the low byte of b |
| `CELLS` | `( n -- bytes )` | the bytes n cells take: `table i cells + @` reads cell i |
| `CELL+` | `( addr -- addr )` | the address of the next cell |

```forth
create pair 2 allot

: main ( -- cell low high )   #1234 pair !  pair @  pair c@  pair 1+ c@ ;
\ main leaves 4660 52 18
```


### Ports

| Word | Effect | |
|---|---|---|
| `P!` | `( value port -- )` | writes the low byte of value to the port |
| `P@` | `( port -- value )` | reads the port, a byte |

A port is a cell, and all sixteen bits of it reach the address bus: the
Spectrum tells #7FFD from #BFFD, and one keyboard row from another, by the
upper eight. Port access is something the program does, not something it
works out. Every `P!` that runs makes its write, in the order written,
also when it writes the same value twice. Every `P@` that runs asks the
port again, also when its answer is dropped.

```forth
: border ( colour -- )   #fe p! ;

: main ( -- answer )     2 border  #fefe p@ ;
\ main leaves 255
```

Nothing answers a port where these examples are run, so the read leaves
255. On a Spectrum it leaves the keys of one keyboard row.


### Frames

| Word | Effect | |
|---|---|---|
| `SYNC` | `( -- )` | waits for the next frame to start |
| `FRAMES` | `( -- n )` | the frames counted since the program started |
| `LINES` | `( n -- t )` | the T-states of n scan lines on the machine built for |
| `PAUSE` | `( t -- )` | takes exactly t T-states and changes nothing else |

The machine interrupts the processor once a frame, fifty times a second.
A program that uses `SYNC` or `FRAMES` gets a handler for that interrupt,
which counts the frame and does nothing else. `SYNC` stops the processor
until the interrupt comes, so what follows it starts at the same point of
every frame, give or take the four T-states a stopped processor steps in.
`FRAMES` is a cell and wraps after about 22 minutes.

```forth
: main ( -- frames t )   sync sync  frames  38 lines ;
\ main leaves 2 8512
```

`PAUSE` is for timing by hand. Its count has to be known when
compiling, and the code for it takes exactly that many T-states: no
register is saved or moved for its sake, and none is changed by it. It
can take 4, any even number from 8, 21, 25, and anything from 28. A count
is a cell, so the longest pause is 65 535 T-states, a little under a
frame. `LINES` of a count known when compiling is an error when it comes
to more than that; of a count only known when the program runs it wraps
like any multiplication.

```forth
8 constant bands
: border ( colour -- )   #fe p! ;
: band ( colour -- )     border  38 lines pause ;
: main ( -- n )          sync  bands times  i band  next  frames ;
\ main leaves 1
```

This paints eight bands of 38 lines down the border of one frame. The
bands start 8 591 T-states apart: the 8 512 of the pause and 79 for the
loop and the write, the same every time. A loop with a `PAUSE` in it is
compiled as it is written, never written out or doubled, so that every
pass of it takes the same time. `0 PAUSE` is no code and still does
that, for a loop that is timed by what its own passes take:

```forth
variable filler
: wait ( n -- )   times  0 pause  i filler c!  next ;
: main ( -- n )   100 wait  filler c@ ;
\ main leaves 0
```

Without it the compiler may run such a loop two passes to a test, which
is faster and so shorter.

None of the words for the machine is reserved: `P!`, `P@`, `SYNC`,
`FRAMES`, `LINES` and `PAUSE`. A program that defines a word, data or a
vector of one of these names means its own wherever it writes the name.
Every other word in these tables is a core word, and defining its name
again is an error.

A frame is 69 888 T-states and a line 224 on the 48K and the Scorpion;
on the 128K they are 70 908 and 228. A program with the handler has to
end below #FDFD on the 48K and below #BDBD on the other two, where the
jump to the handler and the table that leads to it are kept.

### Doubles

A double is 32 bits in two cells, the low cell beneath the high one.

| Word | Effect | |
|---|---|---|
| `UM*` | `( a b -- lo hi )` | unsigned 16 × 16 → 32 |
| `D+` | `( lo hi lo hi -- lo hi )` | |
| `D-` | `( lo hi lo hi -- lo hi )` | |
| `D2*` | `( lo hi -- lo hi )` | |
| `D=` | `( lo hi lo hi -- flag )` | |

```forth
: main ( -- lo hi lo hi )   300 300 um*  0 0  100 times  1000 0 d+  next ;
\ main leaves 24464 1 34464 1
```

Where the compiler can show that a product fits one cell, `UM*` costs what
`*` costs and its high cell is the constant 0. Where it can show that one
of the two is a byte, the product takes eight steps instead of sixteen.

### Control flow

| Words | |
|---|---|
| `IF` … `THEN` | takes a flag; runs the body when it is not zero |
| `IF` … `ELSE` … `THEN` | both sides must leave the same stack depth |
| `EXIT` | leaves the word; the stack must hold what the word's end would |
| n `TIMES` … `NEXT` | runs the body n times; n = 0 runs it not at all |
| `I` | the innermost `TIMES` count, from n−1 down to 0 |
| addr n `WALK` … `NEXT` | runs the body with the address of each of n bytes |
| first count `FOR` name … `NEXT` | runs the body count times; the name leaves first, first+1, … |
| `BY` n | after the name of a `FOR`: the index moves by n each pass, a number or a constant, which may be negative |
| `BEGIN` … flag `UNTIL` | repeats until the flag is not zero |
| `BEGIN` … flag `WHILE` … `REPEAT` | leaves when the flag is zero |
| `BEGIN` … `AGAIN` | repeats until an `EXIT` |

A loop body must leave the stack as deep as it found it. Values the body
changes are carried round the loop. `EXIT` may stand inside a loop, in an
`IF` as a rule: beneath what it leaves, the word's inputs must lie as the
loop found them.

```forth
: powers ( -- n )   1  begin  2*  dup 1000 >  until ;
: total ( -- n )    0  5 times  i +  next ;

: main ( -- n n )   powers total ;
\ main leaves 1024 10
```

`FOR` takes where to start and how many passes to make. Inside its body
the name is a word that leaves the index; nothing is put on the stack.
The name belongs to the body alone, and it cannot be an input of the word
or the index of a loop around it. `BY` sets how far the index moves each
pass, so a loop can step through cells or records, or go down.

```forth
create scores  30 ,  10 ,  20 ,

: sum ( -- n )        0  scores 3 for score by 2  score @ +  next ;
: grid ( -- n )       0  0 3 for row  0 4 for col  row 4 * col + +  next  next ;
: countdown ( -- n )  0  3 3 for n by -1  10 * n +  next ;

: main ( -- a b c )   sum grid countdown ;
\ main leaves 60 66 321
```

### Defining

| Words | |
|---|---|
| `:` name `(` inputs `--` results `)` … `;` | defines a word; the signature is optional |
| n `CONSTANT` name | a word that leaves n, at the cost of a literal |
| `VARIABLE` name | one cell of zeroed data; the name leaves its address |
| n `VALUE` name | one cell of data that starts as n; the name leaves what the cell holds |
| n `TO` name | inside a definition: stores n in the value |
| n `+TO` name | inside a definition: adds n to the value |
| `CREATE` name | data; the name leaves its address |
| n `ALLOT` | after `CREATE`: n zero bytes |
| n `C,` | after `CREATE`: one byte |
| n `,` | after `CREATE`: one cell |
| `Z" text"` | after `CREATE`, or in `BYTES:`: the characters and a zero byte |
| `Z" text"` | inside a definition: leaves the address of the characters, which a zero byte ends |
| `." text"` | inside a definition: prints the text with the word `TYPE`, which `text.zf` has |
| `BYTES:` name n n … `;` | data of one byte for each number; the name leaves its address |
| `CELLS:` name n n … `;` | data of one cell for each number; the name leaves its address |
| `VECTOR` name `(` inputs `--` results `)` | a word whose meaning is chosen while the program runs |
| word `IS` name | inside a definition: from here on the vector means that word |
| `;` `NOINLINE` | after a definition: the word is never written into its callers; every use is a call |
| `;` `INLINE` | after a definition: the word is always written into its callers |
| `;` `BANK` n | after a definition: the word lives in RAM page n |
| `BANK` n | after `CREATE`'s contents, `VARIABLE` name, `VALUE` name or the `;` of a data block: the data lives in RAM page n |
| `;` `RESIDENT` | after a definition: the word lives in memory that is always there |
| `;` `WINDOW` n | after a definition: the word is resident and runs with RAM page n in the window |
| n `PAGED` word | in a definition: runs the word with RAM page n in the window, n being any value |
| `MODULE` name … `END` | what is defined between them is named module.name outside, and by its plain name inside |
| `PUBLIC:` name … `;` | in a module: these names stay plain everywhere |
| `:` name … `;` in a definition | a subword: a word of that definition's own, named word.name outside it |
| `END` attribute | `NOINLINE`, `INLINE`, `BANK` n, `RESIDENT` or `WINDOW` n for every word of the module that does not say otherwise |
| `INCLUDE` file | reads the file here, once; it is looked for beside this file, then in the library |

After `CREATE`, a number can also be a constant defined earlier in the
file.

```forth
3 constant entries
create table  10 c,  20 c,  30 c,
create text   z" abc"
variable count

: last ( -- b )           table entries 1- + c@ ;

: main ( -- b c n )       last  text c@  5 count !  count @ ;
\ main leaves 30 97 5
```

### Tables

A table of numbers is written as a block: `BYTES:` or `CELLS:`, a name,
the numbers, and `;`. Each number fills one byte or one cell, so none
needs a `C,` or a `,` after it, and the `;` says where the table ends. A
number can be a constant defined earlier. A byte is a number from −128 to
255. `CREATE` stays for data that mixes sizes or is `ALLOT`ted.

```forth
3 constant lives

bytes: speeds    40 36 32 27  23 19 15 11 ;
cells: points    0 40 100 300 1200 ;
bytes: start     lives 'A' z" GO" ;

: main ( -- a b c d )   speeds 2 + c@   points 6 + @   start c@   start 2 + c@ ;
\ main leaves 32 300 3 71
```

### Strings

A string can be written where it is used. Inside a definition `Z" text"`
leaves the address of its characters, and a zero byte follows the last.
The text starts after the one space behind `Z"` and runs to the next `"`
on the line. A text written in several places is stored once, and the
text of a word `main` cannot reach is not stored at all. A string in a
word is for reading: give data a name with `CREATE` to write to it.

```forth
: length ( addr -- n )   0 swap  begin  dup c@  while  1+ swap 1+ swap  repeat  drop ;
: greeting ( flag -- addr )   if  z" hello"  else  z" goodbye"  then ;

: main ( -- a b c )   1 greeting length   0 greeting length   z" abc" 1+ c@ ;
\ main leaves 5 7 98
```

### Values

A value is a cell with a name, for what a program keeps between its
words: a score, a position, a mode. Its name leaves what it holds, not an
address, so reading it needs no `@`. `TO` stores what is on top of the
stack in the value named after it, and `+TO` adds to it. A value costs
what a variable costs; only the `@` and `!` are gone from the source.

```forth
3 value lives
0 value score

: hit ( points -- )   +to score ;
: lose ( -- )         -1 +to lives ;

: main ( -- s l )     10 hit  25 hit  lose  score lives ;
\ main leaves 35 2
```

The number before `VALUE` can be a constant defined earlier. A value has
no address to pass on: data that is read through a pointer, or a byte at
a time, stays a `VARIABLE` or a `CREATE`. Inside a word with an input of
the same name the input is meant, and `TO` refuses to store in it.

### Vectors

A vector is a word whose meaning is set while the program runs. `VECTOR`
gives it a name and a signature; `IS` inside a definition makes it mean a
word with the same number of inputs and results. A vector passes at most
three values each way.

```forth
vector shape ( n -- m )

: double ( n -- m )   2* ;
: square ( n -- m )   dup * ;

: main ( -- a b )     double is shape  7 shape
                      square is shape  7 shape ;
\ main leaves 14 49
```

A call to a vector is a call to a jump whose target `IS` writes, so it
costs 10 T-states more than a call to the word itself, and a word a vector
can lead to is never inlined into the vector's callers. Calling a vector
before any `IS` has run returns at once, and its results are then whatever
happened to be in the registers.

### Words in RAM pages

On a machine with paged memory, `BANK` after a definition places the word
in a RAM page. The page appears at #C000 when the word is called and the
caller's page comes back when it returns. Which pages exist depends on the
machine the program is built for (`--machine`):

| Machine | Pages for code |
|---|---|
| `48k` | none |
| `128k` | 0, 1, 3, 4, 6, 7 |
| `scorpion` | 0, 1, 3, 4, 6 to 15 |

Pages 5 and 2 are the memory at #4000 and #8000 that is always there.

```forth
: scale ( n -- m )     3 * ; bank 1
: offset ( n -- m )    scale 10 + ; bank 1
: tidy ( n -- m )      1- ; resident

: main ( -- n )        5 offset tidy ;
\ built for the 128k
\ main leaves 24
```

What placing a word in a page means:

- The word is a call for every word outside its page, so it passes at
  most three values each way. Words of the same page have it written into
  them like any other word, so factoring inside a page costs nothing.
- A call from a word that runs with the same page goes straight to the
  word. A call from anywhere else goes through an entry in resident memory
  that changes the page and changes it back: 245 T-states more on the
  128K, 425 on the Scorpion, and 16 bytes of resident memory for each word
  that is reached that way.
- Data without `BANK`, the stack, vectors and the runtime routines are
  resident, so a banked word uses them like any other word, and `IS` can
  point a vector at a banked word.
- `main` is always resident.
- Everything resident has to end 256 bytes below #C000, which is the
  stack's room, and each page holds 16K.

Data goes in a page the same way, with `BANK` after it. It is only there
while its page is in the window, so only a word that always runs with
that page may name it: one placed there with `BANK`, or a resident one
that asks for the page with `WINDOW`. Other words call those:

```forth
create tiles  10 c,  20 c,  30 c, bank 1
variable drawn bank 1

: tile ( n -- b )      tiles + c@ ; bank 1
: tally ( -- )         drawn @ 1+ drawn ! ; bank 1
: draw ( n -- b )      tile tally ; bank 1
: seen ( -- n )        drawn @ ; bank 1

: main ( -- b n )      2 draw  0 draw  +  seen ;
\ built for the 128k
\ main leaves 40 2
```

The compiler checks the name, not the address. An address of banked data
handed to a word that runs with another page points at whatever that word
has in the window. Data shares its page's 16K with the words there.

`WINDOW` after a definition keeps the word in resident memory and has
page n in the window whenever it runs. That suits a loop over a page of
data: the page's 16K stays free for the data, and the page is changed
once for the whole loop, not once for every item fetched.

```forth
create tiles  10 c,  20 c,  30 c, bank 1

: tile ( n -- b )      tiles + c@ ; bank 1
: total ( -- n )       0  3 times  i tile +  next ; window 1

: main ( -- n )        total ;
\ built for the 128k
\ main leaves 60
```

| | Its code is in | In the window while it runs | May name data of page n |
|---|---|---|---|
| a word with no attribute | resident memory | whatever its caller had | no |
| `; BANK n` | page n | page n | yes |
| `; WINDOW n` | resident memory | page n | yes |

The compiler changes pages wherever a call needs it, and changes back.
When one word calls another that has to find a different page in the
window, the call goes through the callee's entry: it brings the callee's
page in, calls it, and puts the caller's page back before returning. So a
`WINDOW 1` word may call a word in page 3 and find its own data again
afterwards, and a word in page 3 may call a `WINDOW 1` word and go on
running in page 3. Two words that run with the same page call each other
directly and are inlined into each other, wherever their code is. A word
with no attribute needs no page and is called directly from anywhere.
`main` may say `WINDOW` too.

`PAGED` is for a page that is only known when the program runs.
`n PAGED word` runs the word with page n in the window and then puts
back the page that was there. The word has no page of its own, so it
names no data in one; it is handed an address:

```forth
create first-level   11 , bank 1
create second-level  22 , bank 3

: first ( -- addr )     first-level ; window 1
: second ( -- addr )    second-level ; window 3
: size ( level -- n )   @ ;

: main ( -- a b )       first 1 paged size   second 3 paged size ;
\ built for the 128k
\ main leaves 11 22
```

The word that says `PAGED`, the word it runs and the words that one
calls are never moved to a page by the compiler, and a word placed with
`BANK` cannot say it. Nothing checks that the address handed over means
anything in page n.

A program that fits needs none of this, and nothing moves. When the
resident part is too long, the compiler moves words to pages by itself,
the least often called first, until it fits, and says which ones it
moved. How often a word is called is estimated from the loops its calls
sit in, or measured when the program is built with `--tune`. `RESIDENT`
after a definition keeps that word out of this: it never moves. Neither
do `main`, words with `BANK` or `WINDOW`, small words, or words that pass
more than three values. Data never moves. If the program still does not
fit, that is an error.

### Modules

A module is a group of definitions with a name. What it defines is known
outside as `module.name`. Inside it the plain name is enough, and means
the module's own word before one of the same name outside. So two
modules can each have a `step` or a `count`, and a library does not take
names from the program that uses it.

`PUBLIC:` lists the names that are to go by their plain name everywhere.
The rest stay reachable as `module.name`.

```forth
module score
  public: hit total ;

  0 value points
  10 constant each

  : scaled ( n -- m )   each * ;
  : hit ( n -- )        scaled +to points ;
  : total ( -- n )      points ;
end

: main ( -- a b c )   3 hit  4 hit  total  score.points  score.each ;
\ main leaves 70 70 10
```

Words, data, values, constants and vectors are all named this way. A
module can be opened again further on, and sees what it defined before.
There are no modules inside modules.

An attribute after `END` applies to every word of the module that says
nothing on the matter itself: `end noinline`, `end bank 1`, `end
resident`. Constants and data are not touched by it.

```forth
module slow
  : twice ( n -- m )    2* ;
  : thrice ( n -- m )   dup twice + ; inline
end noinline

: main ( -- a b )   5 slow.twice  5 slow.thrice ;
\ main leaves 10 15
```

### Subwords

A definition written in the body of another is that word's subword. It
is known by its plain name in the word and in the word's other subwords,
and nowhere else. Outside it is `word.name`, or `module.word.name` in a
module. So a word that one other word alone uses can be written in that
word, and the module is left with what the rest of the program calls.

```forth
: outer ( -- n )
  2
  : internal1 ( -- x )   234 ;
  : internal2 ( -- y )   543 ;
  internal1 + internal2 -
;

: main ( -- a b )   outer  outer.internal2 ;
\ main leaves -307 543
```

A subword is no part of the body it is written in: the body is what is
left when the subwords are taken out, so it does not matter where among
its words they stand. A subword is a word like any other, with its own
signature and its own attributes after its `;`. It does not see the
inputs of the word it is written in, and takes what it needs as inputs
of its own.

A subword can have subwords in turn. A name is looked for among the
word's own subwords, then among those of each word it is written in,
from the nearest out, then in the module, then outside. An input or an
index still comes before all of these.

```forth
: mean ( a b -- n )
  : total ( a b -- n )      + ;
  : halved ( n -- n )
    : rounded ( n -- n )    1+ ;
    rounded u2/
  ;
  a b total halved
;

: main ( -- n )   3 6 mean ;
\ main leaves 5
```

An attribute of a word is not its subwords'; an attribute after a
module's `END` is, as for every word of the module. `PUBLIC:` cannot name
a subword, and the subwords of a public word are still
`module.word.name`. Only words can be written in a word: constants,
values and data belong outside. A subword is written straight in the
body, not inside `IF` or a loop.

### Files

`INCLUDE` and a file name read that file as part of the program, where
the `INCLUDE` stands and outside any definition or module.

```
include sprites.zf
include levels/first.zf

: main ( -- )   …
```

The file is looked for beside the file that says `INCLUDE`, then in the
library that comes with the compiler. A file is read once, however many
times it is named, so a file can include what it needs without asking
who else has. Definitions can still come in any order, across files too.
An error in an included file is reported with that file's name.

A program of several modules can keep each in a file of the module's
name, as the library does, with every file including the ones it uses.
`examples/raytracer` is laid out so.

### The library

The library is zf80 source that comes with the compiler. Each file holds
one module of the file's name, so including it takes no plain name from
the program, and a word that is not used takes no room.

`screen.zf` knows the Spectrum's screen in character cells, 24 rows of 32:

| Word | Stack effect | Meaning |
|---|---|---|
| `screen.start` | `( -- addr )` | #4000, where the pixels begin |
| `screen.colours` | `( -- addr )` | #5800, where the colours begin |
| `screen.font` | `( -- addr )` | #3C00; character c of the ROM is eight bytes at `c 8 * screen.font +` |
| `screen.columns` `screen.rows` | `( -- n )` | 32 and 24 |
| `screen.pixel-bytes` `screen.colour-bytes` | `( -- n )` | 6144 and 768, the lengths of the two parts |
| `screen.row-below` | `( -- n )` | 256, from one row of a cell's pixels to the next |
| `screen.pixels` | `( row col -- addr )` | the top byte of a cell's pixels; the next seven are 256 apart |
| `screen.colour` | `( row col -- addr )` | the byte of a cell's colour |
| `screen.letter` | `( char -- shape )` | the eight bytes of a character in the ROM |
| `screen.draw` | `( shape row col -- )` | copies the eight bytes of a shape into a cell |

```forth
include screen.zf

bytes: box   #FF #81 #81 #81 #81 #81 #81 #FF ;

: main ( -- a b c )   box 3 4 screen.draw  #47 3 4 screen.colour c!
                      3 4 screen.pixels c@   3 4 screen.pixels 256 + c@   3 4 screen.colour c@ ;
\ main leaves 255 129 71
```

`io.zf` is port #FE: the keyboard read from it, the border written to it.
A row is one of the keyboard's eight half rows, named by its keys from
bit 0 to bit 4.

| Word | Stack effect | Meaning |
|---|---|---|
| `io.keys` | `( row -- bits )` | the keys of a row held now, a 1 for each, in bits 0 to 4 |
| `io.pressed` | `( -- char )` | the character of a key held now, or 0; ENTER is 13, SPACE 32, a shift alone is no key |
| `io.border` | `( colour -- )` | sets the border, 0 to 7, and leaves the speaker as it was |
| `io.row-caps-zxcv` `io.row-asdfg` `io.row-qwert` `io.row-12345` | `( -- row )` | the left half rows, bottom to top |
| `io.row-09876` `io.row-poiuy` `io.row-enter-lkjh` `io.row-space-sym-mnb` | `( -- row )` | the right half rows, top to bottom |

```forth
include io.zf

: q-held? ( -- flag )   io.row-qwert io.keys 1 and ;

: main ( -- a b )   2 io.border  q-held?  io.pressed ;
\ main leaves 0 0
```

`sound.zf` is the beeper, the speaker behind bit 4 of the same port. It
includes `io.zf`, so that a beep keeps the border and a new border keeps
the speaker.

| Word | Stack effect | Meaning |
|---|---|---|
| `sound.beep` | `( duration pitch -- )` | a note: tenths of a millisecond, and semitones from middle C, −35 to 69 |
| `sound.tone` | `( count delay -- )` | count half waves: 177 T-states each with no delay, 172 and 41 for each count with one |
| `sound.flip` | `( -- )` | moves the speaker the other way |

The program does nothing else while a beep sounds. The beeper is timed
for the code of `-O2` and `-O3`; at `-Os` a half wave is 28 T-states
longer and 2 more for each count of delay, so every note is 5% flat, and
8% three octaves above middle C.

`text.zf` prints: 24 rows of 32 characters, drawn straight into screen
memory in the colours that are set. Its words keep their plain names. A
row that is full goes on at the start of the next and the last row at the
top; nothing scrolls. `." text"` in a definition prints its text with
this `TYPE`, or with a `TYPE` of the program's own.

| Word | Stack effect | Meaning |
|---|---|---|
| `AT` | `( row col -- )` | puts the cursor there |
| `EMIT` | `( char -- )` | prints one character and moves on |
| `TYPE` | `( addr -- )` | prints the characters up to a zero byte |
| `CR` | `( -- )` | goes to the start of the next row |
| `SPACE` `SPACES` | `( -- )` `( n -- )` | prints one space, or n |
| `.` `U.` | `( n -- )` | prints a number in decimal, signed or unsigned, and a space |
| `text.ink` `text.paper` | `( colour -- )` | sets one of the two colours, 0 to 7; not plain names, since games have an ink and a paper of their own |
| `CLS` | `( -- )` | wipes the screen to the colours that are set; the cursor goes to the top left |
| `text.row` `text.col` | `( -- n )` | where the next character goes |
| `text.attr` | value | the colour byte itself, bright and flash included; black on white at first |
| `text.font` | value | character c is the eight bytes at `text.font` + 8 c; the ROM's at first |
| `text.base` | value | the screen printed on, #4000 at first; the 128's other screen is at #C000 |

```forth
include text.zf

: main ( -- row col )   2 text.paper 7 text.ink cls
                        10 4 at ." SCORE " 1200 .
                        text.row text.col ;
\ main leaves 10 15
```

`pages.zf` moves bytes from one RAM page to another. Only one page is in
the window at a time, so they go by way of 64 bytes of resident memory:

| Word | Stack effect | Meaning |
|---|---|---|
| `pages.move` | `( from from-page to to-page n -- )` | copies n bytes at an address in one page to an address in another |

```forth
include pages.zf

create plan   1 c,  2 c,  3 c,  4 c, bank 1
create copy   4 allot bank 4

: source ( -- addr )   plan ; window 1
: target ( -- addr )   copy ; window 4
: last ( -- b )        copy 3 + c@ ; window 4

: main ( -- b )        source 1 target 4 4 pages.move  last ;
\ built for the 128k
\ main leaves 4
```

`ay.zf` drives the sound chip of the 128:

| Word | Stack effect | Meaning |
|---|---|---|
| `ay.set` | `( value register -- )` | writes one register of the chip |
| `ay.tone!` | `( period voice -- )` | sets the tone period of a voice, twelve bits |
| `ay.volume!` | `( level voice -- )` | sets the volume of a voice, 0 to 15 |
| `ay.mixer!` | `( bits -- )` | sets register 7, which voices sound and how |
| `ay.voice-a` `ay.voice-b` `ay.voice-c` | `( -- n )` | 0, 1 and 2 |
| `ay.tones-only` | `( -- bits )` | for the mixer: three tones, no noise |
| `ay.loudest` `ay.silent` | `( -- level )` | 15 and 0 |

## What `main` returns

`main` may leave values. The compiled program stores them in memory and
returns the top one in HL to whoever called the image, which is how the
benchmark kernels report their checksums.

`main` may also never return. A program that draws or plays for as long
as the machine is on ends its `main` in a loop with no way out, such as
`: main ( -- ) begin 1 #fe p! 2 #fe p! again ;`. It leaves nothing, and
`zf80 --profile` and `--tune`, which run a program to its end, refuse it.

## What the compiler rejects

| Source | Message |
|---|---|
| `: helper 1 ;` | program has no 'main' word |
| `: dup ( n -- m ) 1+ ; : main 5 dup ;` | 'dup' is a core word and cannot be defined again |
| `variable swap : main 1 ;` | 'swap' is a core word and cannot be defined again |
| `: main 300 lines ;` | 300 LINES is 67200 T-states, more than the 65535 a cell holds |
| `create b 100 , : main b @ pause ;` | PAUSE needs a number of T-states that is known when compiling |
| `: main 5 pause ;` | PAUSE cannot take exactly 5 T-states; it can take 4, any even number from 8, 21, 25, and anything from 28 |
| `: main dup ;` | 'main' cannot take inputs |
| `: main foo ;` | unknown word 'foo' |
| `: x 1 ; : x 2 ; : main x ;` | 'x' is already defined |
| `: main 1 2 +` | definition of 'main' is not closed with ';' |
| `: main 70000 ;` | 70000 does not fit in 16 bits |
| `5 dup` | expected CONSTANT or VALUE after a number outside a definition |
| `: main 1 to ;` | TO needs the name of a value after it |
| `variable v : main 1 to v ;` | 'v' is not a value, so TO cannot store in it |
| `0 value n : f ( n -- ) 1 +to n ; : main 2 f ;` | 'n' is an input of this word, so +TO cannot store in it |
| `: main 1 if 2 then ;` | IF and ELSE leave different stack depths |
| `: main 3 times 1 next ;` | TIMES body changes the stack depth by 1 |
| `: main 3 times + next ;` | stack underflow at '+' inside a loop or IF |
| `: main i ;` | 'I' outside a TIMES loop |
| `module m : a ; end : main a ;` | unknown word 'a'; module 'm' has one, reached as m.a |
| `module m : a ;` | 'MODULE' is not closed with 'END' |
| `module a module b end end` | a module cannot be inside another |
| `: main ; end` | END without a MODULE |
| `: b : a ; ; : main a ;` | unknown word 'a'; word 'b' has one, reached as b.a |
| `: a 1 : b 2 ; : main a b ;` | definition of 'a' is not closed with ';' |
| `: main 1 if : a ; then ;` | ':' inside IF or a loop; a subword is defined straight in a word's body |
| `module m public: a.b ; : a : b ; ; end` | 'a.b' is a subword and cannot be made public |
| `module m : a end` | 'END' inside a definition; is a ';' missing? |
| `module m public: a ; end` | 'a' is made public, but module 'm' does not define it |
| `public: main ; : main ;` | PUBLIC: belongs inside a module |
| `module m : a ; : a ; end : main ;` | 'm.a' is already defined |
| `include nope.zf` | cannot find 'nope.zf' to include |
| `module m include nope.zf end` | INCLUDE belongs outside a module |
| `: main include nope.zf ;` | 'INCLUDE' inside a definition; is a ';' missing? |
| `bytes: t 1 2` | 'BYTES:' is not closed with ';' |
| `bytes: t 1 c, ;` | expected a number or ';' in BYTES:, found 'c,' |
| `bytes: t 256 ;` | 256 does not fit in a byte |
| `cells: t z" ab" ;` | a string goes in BYTES:, not in CELLS: |
| `: main bytes: ;` | BYTES: belongs outside a definition |
| `: main 0 3 for next ;` | FOR needs a name for its index |
| `: main 0 3 for x 1 next ;` | FOR body changes the stack depth by 1 |
| `: main 0 3 for x by 0 next ;` | BY 0 would never move the index |
| `variable v : main 0 3 for x by v next ;` | 'v' is not a constant, so BY cannot step by it |
| `: f ( x -- ) 0 3 for x next ; : main 1 f ;` | 'x' is already an input of this word |
| `: main 0 3 for x 0 3 for x next next ;` | 'x' is already the index of a loop around this one |
| `: main 0 3 for x 1 to x next ;` | 'x' is the index of a loop, so TO cannot store in it |
| `: main by ;` | BY belongs after the name of a FOR index |
| `: main 5 exit 6 ;` | EXIT in 'main' leaves a different number of values than its end |
| `: f 1 f ; : main f ;` | recursive word 'f' needs a signature |
| `: f ( a a -- b ) a ; : main 1 2 f ;` | input name 'a' is used twice |
| `: f ( a b -- c ) 1 ; : main 1 2 f ;` | 'f' does not consume all of its inputs |
| `: f ( a b -- c ) 1 2 ; : main 1 2 f ;` | 'f' leaves 3 values beneath its results |
| `: f ( a b c d -- e ) a 1 < if b exit then a 1- b c d f ; : main 1 2 3 4 f ;` | 'f' stays a call and needs more than three register pairs at once, which is not supported yet |
| `vector v ( a b c d -- e ) : main 1 ;` | vector 'v' passes more than three values one way |
| `vector v ( a -- b ) vector v ( a -- b ) : main 1 ;` | 'v' is already defined |
| `vector v ( a -- b ) : f ( a b -- c ) + ; : main f is v 1 v ;` | 'f' takes 2 values and leaves 1, but 'v' takes 1 and leaves 1 |
| `: f ( a -- b ) 1+ ; : g ( a -- b ) 1- ; : main f is g 1 ;` | 'g' is not a vector |
| `: f ( a -- b ) 1+ ; : main f is ;` | IS needs the name of a vector after it |
| `vector v ( a -- b ) create d 1 c, : main d is v 1 v ;` | 'd' is not a word a vector can lead to |
| `: f ( a -- b ) 1+ ; inline noinline : main 1 f ;` | a word cannot be both INLINE and NOINLINE |
| `: f ( n -- m ) dup if 1- f then ; inline : main 3 f ;` | 'f' calls itself and cannot be INLINE |
| `: f ( a b c d -- e ) + + + ; noinline : main 1 2 3 4 f ;` | 'f' is NOINLINE and passes more than three values one way |
| `: f ( a -- b ) 1+ ; bank 1 inline : main 1 f ;` | a word that runs with a page of its own stays a call; it cannot also say INLINE |
| `: f ( a -- b ) 1+ ; window 1 inline : main 1 f ;` | a word that runs with a page of its own stays a call; it cannot also say INLINE |
| `: f ( a -- b ) 1+ ; bank : main 1 f ;` | BANK needs a page number |
| `create t 1 c, bank : main 1 ;` | BANK needs a page number |
| `: f ( a -- b ) 1+ ; window : main 1 f ;` | WINDOW needs a page number |
| `: f ( a -- b ) 1+ ; bank 1 window 1 : main 1 f ;` | a word placed in a page runs with that page; it cannot also say WINDOW |
| `: f ( a -- b ) 1+ ; bank 1 resident : main 1 f ;` | a word cannot be placed both in a page and in memory that is always there |

Placing words in pages is checked against the machine:

| Machine | Source | Message |
|---|---|---|
| 48k | `: f ( a -- b ) 1+ ; bank 1 : main 1 f ;` | 'f' is placed in RAM page 1, but the 48k has no paged memory |
| 128k | `: f ( a -- b ) 1+ ; bank 5 : main 1 f ;` | the 128k has no RAM page 5 for code; it has 0, 1, 3, 4, 6, 7 |
| 128k | `: f ( a -- b ) 1+ ; bank 8 : main 1 f ;` | the 128k has no RAM page 8 for code; it has 0, 1, 3, 4, 6, 7 |
| scorpion | `: f ( a -- b ) 1+ ; bank 16 : main 1 f ;` | the scorpion has no RAM page 16 for code; it has 0, 1, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15 |
| 128k | `: main 1 ; bank 1` | 'main' is where the program starts and cannot be placed in a page |
| 48k | `create t 1 c, bank 1 : f ( -- b ) t c@ ; bank 1 : main f ;` | 't' is placed in RAM page 1, but the 48k has no paged memory |
| 128k | `create t 1 c, bank 5 : main 1 ;` | the 128k has no RAM page 5 for data; it has 0, 1, 3, 4, 6, 7 |
| 128k | `create t 1 c, bank 1 : main t c@ ;` | 't' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it |
| 128k | `create t 1 c, bank 1 : f ( -- b ) t c@ ; bank 3 : main f ;` | 't' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it |
| 128k | `create t 1 c, bank 1 : f ( -- b ) t c@ ; window 3 : main f ;` | 't' is in RAM page 1; only a word with BANK 1 or WINDOW 1 can use it |
| 48k | `: f ( a -- b ) 1+ ; window 1 : main 1 f ;` | 'f' wants RAM page 1 in the window, but the 48k has no paged memory |
| 128k | `: f ( a -- b ) 1+ ; window 5 : main 1 f ;` | the 128k has no RAM page 5 for the window; it has 0, 1, 3, 4, 6, 7 |
| 128k | `: f ( a b c d -- e ) + + + ; window 1 : main 1 2 3 4 f ;` | 'f' runs with a page in the window and passes more than three values one way |
| 128k | `: f ( a b c d -- e ) + + + ; bank 1 : main 1 2 3 4 f ;` | 'f' is placed in a page and passes more than three values one way |
| 48k | `: f ( a -- n ) @ ; : main 0 1 paged f ;` | PAGED needs a machine with RAM pages; this is built for the 48k |
| 128k | `: f ( a -- n ) @ ; bank 1 : main 0 1 paged f ;` | 'f' has a page of its own, and PAGED would give it another |
| 128k | `: f ( a -- n ) @ ; : g ( -- n ) 0 1 paged f ; bank 3 : main g ;` | 'g' is placed in a page and cannot change the page it runs in |
| 128k | `: main 1 paged ;` | PAGED needs the name of a word after it |

Every message comes with the line and column of the word that caused it.

## Planned, not built yet

These are in the design and are not accepted today:

- `?IF` and `LEAVE`. `DO … LOOP` and `+LOOP` are not planned any more:
  `FOR` with `BY` does their work.
- `D<` and `D2/`.
- Naming values inside a body with `{ a b }` and rebinding with `TO`.
- Byte tags in signatures, such as `( len:b -- )`.
- `CODE` words and dispatch tables.
- Expressions outside definitions, other than a literal before `CONSTANT`.
