import pytest

SUM_OF_LOW_BYTES = sum((1000 - i) & 255 for i in range(300))

# A word that keeps its inputs in static slots, since a loop takes the
# registers, and reads them again in a later block after calling `{callee}`.
SLOTS_READ_AFTER_A_CALL = (
    ": w ( a b c -- r ) a b c 4 times rot next + + a 1 < if exit then "
    "a 1- b 3 + c 5 + {callee} + dup 0 < if 1+ then a + b + c + ; "
)

PROGRAMS = [
    pytest.param(": main ;", (), id="empty"),
    pytest.param(": main 7 ;", (7,), id="literal"),
    pytest.param(": main 1 2 3 ;", (1, 2, 3), id="several-results"),
    pytest.param(": main 2 3 + ;", (5,), id="add"),
    pytest.param(": main 10 3 - ;", (7,), id="sub"),
    pytest.param(": main 1 2 - ;", (0xFFFF,), id="sub-wraps"),
    pytest.param(": main $ffff 1 + ;", (0,), id="add-wraps"),
    pytest.param(": main 1 2 3 rot ;", (2, 3, 1), id="stack-shuffle"),
    pytest.param(": main 5 1+ 1+ 1- ;", (6,), id="prelude-calls"),
    pytest.param(": add3 + + ; : main 1 2 3 add3 ;", (6,), id="call-with-arguments"),
    pytest.param(": pair 1 2 ; : main pair + ;", (3,), id="call-with-several-results"),
    pytest.param(
        ": sub ( a b -- d ) b a - ; : main 10 3 sub ;",
        (0xFFF9,),
        id="named-inputs",
    ),
    pytest.param(
        ": twice ( n -- n ) dup + ; : main 3 twice twice twice ;",
        (24,),
        id="same-word-called-repeatedly",
    ),
    pytest.param(": main 0 200 times i 1+ + next ;", (20100,), id="running-total"),
    pytest.param(": main 7 0 times 1+ next ;", (7,), id="zero-iterations"),
    pytest.param(": main 0 3 times dup + i + next ;", (10,), id="index-counts-down"),
    pytest.param(": main 0 3 times 4 times 1+ next next ;", (12,), id="nested-loops"),
    pytest.param(
        ": main 1 2 3 times swap next ;",
        (2, 1),
        id="loop-permutes-carried-values",
    ),
    pytest.param(
        ": main 1 2 3 4 times rot next ;",
        (2, 3, 1),
        id="loop-rotates-carried-values",
    ),
    pytest.param(
        ": bump ( n -- n ) 2 times 1+ next ; : main 5 bump bump ;",
        (9,),
        id="loop-inside-a-called-word",
    ),
    pytest.param(": main 0 300 times 1+ next ;", (300,), id="more-than-255-iterations"),
    pytest.param(": main 21 2* ;", (42,), id="double"),
    pytest.param(
        "create b 4 allot : main $81 b c! 3 b 1+ c! 0 b 4 walk c@ $80 and if 1+ then next ;",
        (1,),
        id="branch-on-a-masked-byte",
    ),
    pytest.param(
        "create b 4 allot : main 5 b c! 0 b 4 walk c@ 255 and if 1+ then next ;",
        (1,),
        id="branch-on-a-byte-masked-with-255",
    ),
    pytest.param(
        "create b 4 allot : main 5 b c! 9 b 1+ c! 0 b 4 walk c@ 5 xor if 1+ then next ;",
        (3,),
        id="branch-on-a-byte-xor",
    ),
    pytest.param(
        ": main 0 5 times 3 times 1+ next next ;",
        (15,),
        id="nested-loops-that-never-read-their-index",
    ),
    pytest.param(
        ": main 0 4 times dup 2 < if 1+ then next ;",
        (2,),
        id="unread-index-with-an-if-in-the-body",
    ),
    pytest.param(
        "create b 3 allot : main 7 b c! 0 3 times b c@ 7 = if 1+ then next ;",
        (3,),
        id="byte-equal-to-a-small-constant",
    ),
    pytest.param(
        "create b 3 allot : main 7 b c! 0 3 times b c@ $107 = if 1+ then next ;",
        (0,),
        id="byte-never-equals-a-wide-constant",
    ),
    pytest.param(
        "create b 3 allot : main 7 b c! 0 3 times b c@ 7 = + next ;",
        (0xFFFD,),
        id="byte-equality-as-a-value",
    ),
    pytest.param(": main 0 6 times i 3 = if 10 + then next ;", (10,), id="equal-to-constant"),
    pytest.param(": main 0 6 times i 3 = + next ;", (0xFFFF,), id="equality-flag-as-a-value"),
    pytest.param(": main 0 3 6 times dup i = if swap 1+ swap then next drop ;", (1,), id="equal-registers"),
    pytest.param(": main 0 4 times i $1ff + $200 = if 1+ then next ;", (1,), id="equality-compares-both-bytes"),
    pytest.param(": main 0 4 times i 0= if 7 + then next ;", (7,), id="zero-test"),
    pytest.param(": main 0 begin 1+ dup 5 = until ;", (5,), id="begin-until"),
    pytest.param(": main 0 10 begin dup 0 > while 1- swap 2 + swap repeat drop ;", (20,), id="begin-while-repeat"),
    pytest.param(": main 1 begin dup 100 > if exit then 2* again ;", (128,), id="begin-again-with-exit"),
    pytest.param(": main 3 4 begin 1+ dup 9 = until + ;", (12,), id="begin-leaves-lower-slots-alone"),
    pytest.param("create v 2 allot : main $1234 v ! v @ ;", (0x1234,), id="cell-at-a-fixed-address"),
    pytest.param(
        "create a 6 allot : main 3 times i 1000 + a i 2* + ! next a 2 + @ a 4 + @ + ;",
        (2003,),
        id="cells-through-a-computed-address",
    ),
    pytest.param("create v 2 allot : main v v ! v @ v - ;", (0,), id="store-an-address-at-itself"),
    pytest.param("create t 65 c, 66 c, $1234 , : main t c@ t 1+ c@ + t 2 + @ + ;", (0x12B7,), id="initialised-data"),
    pytest.param(
        'create s z" ab c" : main 0 s begin dup c@ dup while rot + swap 1+ repeat drop drop ;',
        (326,),
        id="zero-terminated-string",
    ),
    pytest.param(": main 0 5 times i 7 * + next ;", (70,), id="multiply-by-a-literal"),
    pytest.param(": main 0 4 times i 300 + 25173 * + next ;", (0x3c6e,), id="multiply-by-a-large-literal"),
    pytest.param(": main 0 3 times i $8001 + u2/ + next ;", (0xc002,), id="logical-shift-right"),
    pytest.param("create p 1 allot : main 9 p c! p c@ 1+ p c! p c@ ;", (10,), id="byte-at-a-fixed-address"),
    pytest.param(
        ": main 1 2 3 4 20 times rot 1+ next + + + ;",
        (30,),
        id="four-values-carried-through-a-loop",
    ),
    pytest.param(
        ": main 1 2 3 4 5 6 9 times swap rot next ;",
        (1, 2, 3, 6, 5, 4),
        id="six-values-on-the-stack-across-a-loop",
    ),
    pytest.param(
        ": main 0 256 times dup 5 < if 1+ then next ;",
        (5,),
        id="byte-counter-tested-after-an-if",
    ),
    pytest.param(
        ": main 0 255 times dup 5 < if 1+ then next ;",
        (5,),
        id="byte-counter-of-255-tested-after-an-if",
    ),
    pytest.param(
        ": f ( a b c -- r ) a 1 < if b c + exit then a 1- b c f a + b + c + ; "
        ": main 3 10 20 f ;",
        (126,),
        id="recursion-with-more-live-values-than-registers",
    ),
    pytest.param(
        ": g ( a b c -- r ) a 1 < if b c + exit then "
        "a 1- c b g  a 2 - b c g +  a + b + c + ; "
        ": main 4 3 5 g ;",
        (134,),
        id="two-recursive-calls-with-spilled-values",
    ),
    pytest.param(
        SLOTS_READ_AFTER_A_CALL.format(callee="w") + ": main 3 10 20 w ;",
        (294,),
        id="slots-read-after-a-call-to-the-word-itself",
    ),
    pytest.param(
        SLOTS_READ_AFTER_A_CALL.format(callee="g")
        + ": g ( a b c -- r ) a c b w a + ; : main 3 10 20 w ;",
        (297,),
        id="slots-read-after-a-call-that-comes-back-through-another-word",
    ),
    pytest.param(
        "vector back ( a b c -- r ) "
        + SLOTS_READ_AFTER_A_CALL.format(callee="back")
        + ": main w is back 3 10 20 w ;",
        (294,),
        id="slots-read-after-a-vector-that-leads-back",
    ),
    pytest.param(
        "vector back ( a b c -- r ) : turn ( a b c -- r ) a c b w a + ; noinline "
        + SLOTS_READ_AFTER_A_CALL.format(callee="back")
        + ": main turn is back 3 10 20 w ;",
        (297,),
        id="slots-read-after-a-vector-that-leads-back-through-a-word",
    ),
    pytest.param(
        ": leaf ( n -- n ) 1+ ; noinline "
        + SLOTS_READ_AFTER_A_CALL.format(callee="drop drop leaf")
        + ": main 3 10 20 w ;",
        (69,),
        id="slots-read-after-a-call-that-cannot-come-back",
    ),
    pytest.param(
        ": scale ( a n -- s ) 0 n times a + next ; : main 7 5 scale ;",
        (35,),
        id="named-inputs-survive-a-loop",
    ),
    pytest.param(
        ": pick ( a b f -- x ) f if a else b then ; "
        ": main 0 4 times 10 20 i 2 < pick + next ;",
        (60,),
        id="named-inputs-survive-an-if",
    ),
    pytest.param(
        ": main 5 9 3 times swap next 2 times 1+ next ;",
        (9, 7),
        id="loop-leaves-untouched-slots-alone",
    ),
    pytest.param(": main 0 10 times i 5 < if 1+ then next ;", (5,), id="less-than-constant"),
    pytest.param(": main 0 10 times i 5 u< if 1+ then next ;", (5,), id="unsigned-less-than-constant"),
    pytest.param(
        ": main 0 4 times i $7ffe + $8000 u< if 1+ then next ;",
        (2,),
        id="unsigned-less-than-across-the-sign-bit",
    ),
    pytest.param(
        ": main 0 4 times i $fffe + 2 u< if 1+ then next ;",
        (2,),
        id="unsigned-less-than-sees-minus-one-as-the-largest",
    ),
    pytest.param(
        "create b $90 c, $80 c, : main b c@ 256 * b 1+ c@ 256 * u< b 1+ c@ 256 * b c@ 256 * u< ;",
        (0, 0xFFFF),
        id="unsigned-less-than-of-values-read-from-memory",
    ),
    pytest.param(
        "create b 40 allot : main 0 b begin dup b 40 + u< while swap 1+ swap 3 + repeat drop ;",
        (14,),
        id="unsigned-less-than-ends-a-loop-over-addresses",
    ),
    pytest.param(": main 3 5 u< 5 3 u< -1 1 u< 1 -1 u< ;", (0xFFFF, 0, 0, 0xFFFF), id="unsigned-less-than-of-constants"),
    pytest.param(
        "create flags 64 allot create steps 3 c, "
        ": main steps c@ dup 2* begin dup 64 < while 1 over flags + c! over + repeat 2drop "
        "flags 6 + c@ flags 9 + c@ + flags 7 + c@ + ;",
        (2,),
        id="index-bounded-loop-that-stores-through-a-pointer",
    ),
    pytest.param(
        "create flags 64 allot create steps 5 c, 3 c, "
        ": strike ( n -- ) dup 2* begin dup 64 < while 1 over flags + c! over + repeat 2drop ; "
        ": main 0 2 times steps i + c@ strike 1+ next flags 10 + c@ + flags 6 + c@ + flags 63 + c@ + ;",
        (5,),
        id="index-bounded-loop-inside-a-counted-loop",
    ),
    pytest.param(
        ": main 0 10 times i 5 - -2 < if 1+ then next ;",
        (3,),
        id="less-than-negative-constant",
    ),
    pytest.param(
        ": main 0 4 times i $7ffe + 1 < if 1+ then next ;",
        (2,),
        id="less-than-is-signed",
    ),
    pytest.param(
        ": main 0 4 times i $7ffc + -2 < if 1+ then next ;",
        (0,),
        id="less-than-survives-positive-overflow",
    ),
    pytest.param(
        ": main 0 4 times i $8000 + 2 < if 1+ then next ;",
        (4,),
        id="less-than-survives-negative-overflow",
    ),
    pytest.param(": main 0 4 times i 2 < + next ;", (0xFFFE,), id="flag-used-as-a-value"),
    pytest.param(
        ": main 0 3 6 times dup i < if swap 1+ swap then next drop ;",
        (2,),
        id="less-than-between-two-registers",
    ),
    pytest.param(
        ": main 0 6 times i 3 > if 1+ then next ;",
        (2,),
        id="greater-than",
    ),
    pytest.param(
        ": main 0 10 times i 5 < if 1+ else 2 + then next ;",
        (15,),
        id="if-else",
    ),
    pytest.param(
        ": main 0 10 times i 5 < if else 2 + then next ;",
        (10,),
        id="empty-if-branch",
    ),
    pytest.param(
        ": f ( n -- m ) dup 5 < if exit then 100 + ; : main 0 8 times i f + next ;",
        (328,),
        id="exit-from-an-inlined-word",
    ),
    pytest.param(
        ": clamp ( v lo hi -- c ) v lo < if lo exit then v hi > if hi exit then v ; "
        ": main 0 20 times i 5 15 clamp + next ;",
        (195,),
        id="two-exits-with-named-inputs",
    ),
    pytest.param(
        ": fib ( n -- f ) dup 2 < if exit then dup 1- fib swap 2 - fib + ; "
        ": main 10 fib ;",
        (55,),
        id="recursion",
    ),
    pytest.param(
        ": tri ( n acc -- t ) n 1 < if acc exit then n 1- n acc + tri ; "
        ": main 4 0 tri ;",
        (10,),
        id="recursion-with-two-inputs",
    ),
    pytest.param(
        ": find ( wanted -- flag ) 3 times i wanted = if -1 exit then next 0 ; "
        ": main 1 find 7 find ;",
        (0xFFFF, 0),
        id="exit-from-a-loop-in-a-word-with-named-inputs",
    ),
    pytest.param(
        ": both ( a b -- n ) 4 times i a = if 3 times i b = if 100 exit then next then next 0 ; "
        ": main 2 1 both 2 5 both ;",
        (100, 0),
        id="exit-from-a-loop-inside-a-loop",
    ),
    pytest.param(
        ": counted ( n -- m ) 0 begin 1+ dup n = if exit then dup 9 = until ; "
        ": main 4 counted 20 counted ;",
        (4, 9),
        id="exit-from-a-begin-loop-above-a-named-input",
    ),
    pytest.param(
        "create t 3 c, 5 c, 8 c, "
        ": index-of ( b -- i ) 0 3 for k t k + c@ b = if k exit then next -1 ; "
        ": main 5 index-of 4 index-of ;",
        (1, 0xFFFF),
        id="exit-from-a-for-loop-with-its-index",
    ),
    pytest.param(
        "create t 3 c, 5 c, 8 c, "
        ": holds? ( b -- flag ) t 3 walk c@ b = if -1 exit then next 0 ; "
        ": main 8 holds? 4 holds? ;",
        (0xFFFF, 0),
        id="exit-from-a-walk",
    ),
    pytest.param(
        ": even ( n -- f ) dup 1 < if drop 1 exit then 1- odd ; "
        ": odd ( n -- f ) dup 1 < if drop 0 exit then 1- even ; "
        ": main 6 even 7 even + 10 + ;",
        (11,),
        id="mutual-recursion",
    ),
    pytest.param(
        ": fib ( n -- f ) dup 2 < if exit then dup 1- fib swap 2 - fib + ; "
        ": main 0 6 times i fib + next ;",
        (12,),
        id="recursive-call-inside-a-loop",
    ),
    pytest.param(
        ": depth ( n -- d ) dup 1 < if drop 0 exit then 1- depth 1+ ; "
        ": main 300 depth ;",
        (300,),
        id="recursive-argument-wider-than-a-byte",
    ),
    pytest.param(": main 0 5 times i 1000 + + next ;", (5010,), id="add-a-large-constant"),
    pytest.param(": main 0 5 times i 300 - + next ;", (0xFA2E,), id="subtract-a-large-constant"),
    pytest.param(
        ": main 0 6 times i 3 - 0 < if 1+ then next ;",
        (3,),
        id="less-than-zero",
    ),
    pytest.param(
        ": main 0 6 times i 3 - 0 < + next ;",
        (0xFFFD,),
        id="less-than-zero-as-a-value",
    ),
    pytest.param(
        ": main 0 6 times 3 i < if 1+ then next ;",
        (2,),
        id="constant-less-than-a-register",
    ),
    pytest.param(
        ": pair ( n -- a b ) dup 1 < if 7 exit then 1- pair swap 1+ swap ; "
        ": main 3 pair ;",
        (3, 7),
        id="recursion-with-two-results",
    ),
    pytest.param(": main $f0f0 $ff00 and ;", (0xF000,), id="and"),
    pytest.param(": main $f0f0 $ff00 or ;", (0xFFF0,), id="or"),
    pytest.param(": main $f0f0 $ff00 xor ;", (0x0FF0,), id="xor"),
    pytest.param(": mask ( n -- n ) $0ff0 and ; : main $1234 mask ;", (0x0230,), id="and-constant"),
    pytest.param(": flip ( a b -- c ) xor ; : main $1234 $00ff flip ;", (0x12CB,), id="xor-registers"),
    pytest.param(": main $81 rol8 ;", (0x03,), id="rotate-byte"),
    pytest.param(": main $1234 rol8 ;", (0x68,), id="rotate-ignores-the-high-byte"),
    pytest.param(
        "create cell 2 allot : main 7 cell c! cell c@ ;",
        (7,),
        id="store-and-fetch-a-byte",
    ),
    pytest.param(
        "create cell 1 allot : main 300 cell c! cell c@ ;",
        (44,),
        id="store-keeps-the-low-byte",
    ),
    pytest.param(
        "create a 2 allot create b 2 allot : main b a - ;",
        (2,),
        id="data-is-laid-out-in-order",
    ),
    pytest.param(
        "create buf 3 allot "
        ": main buf 3 walk 5 swap c! next  0 buf 3 walk c@ + next ;",
        (15,),
        id="walk-fills-then-sums",
    ),
    pytest.param(
        "create buf 4 allot "
        ": main 1 buf 4 walk over swap c! 2* next drop  buf 3 + c@ ;",
        (8,),
        id="walk-carries-a-value",
    ),
    pytest.param(
        "create buf 2 allot : main 0 buf 2 walk drop 3 times 1+ next next ;",
        (6,),
        id="times-inside-walk",
    ),
    pytest.param(
        "create buf 4 allot "
        ": main 0 2 times buf 4 walk c@ + 1+ next next ;",
        (8,),
        id="walk-inside-times",
    ),
    pytest.param(
        "create buf 5 allot : main 0 buf 0 walk drop 1+ next ;",
        (0,),
        id="walk-of-nothing",
    ),
    pytest.param(
        "create buf 300 allot "
        ": main buf 300 walk 1 swap c! next  0 buf 300 walk c@ + next ;",
        (300,),
        id="walk-longer-than-a-byte-counter",
    ),
    pytest.param(
        "create b 1 allot : main 255 b c! $01ff b c@ + ;",
        (0x02FE,),
        id="adding-a-byte-carries-into-the-high-byte",
    ),
    pytest.param(
        "create buf 3 allot "
        ": main buf 3 walk 200 swap c! next  0 buf 3 walk c@ + next ;",
        (600,),
        id="byte-sum-grows-past-a-byte",
    ),
    pytest.param(
        "create b 1 allot : main $55 b c! $1200 b c@ xor ;",
        (0x1255,),
        id="xor-of-a-cell-with-a-byte-keeps-the-high-byte",
    ),
    pytest.param(
        "create b 1 allot : main $55 b c! $1200 b c@ or ;",
        (0x1255,),
        id="or-of-a-cell-with-a-byte-keeps-the-high-byte",
    ),
    pytest.param(
        "create b 1 allot : main $ff b c! $1234 b c@ and ;",
        (0x34,),
        id="and-with-a-byte-clears-the-high-byte",
    ),
    pytest.param(
        "create b 1 allot : main $f5 b c! b c@ $0f and ;",
        (5,),
        id="and-of-a-byte-with-a-constant",
    ),
    pytest.param(
        "create b 2 allot : main 5 b c! 9 b 1+ c! b 1+ c@ b c@ - ;",
        (4,),
        id="difference-of-two-bytes",
    ),
    pytest.param(
        "create b 2 allot : main 9 b c! 5 b 1+ c! b 1+ c@ b c@ - ;",
        (0xFFFC,),
        id="difference-of-two-bytes-goes-negative",
    ),
    pytest.param(
        "create b 1 allot : main $81 b c! b c@ rol8 b c! b c@ ;",
        (3,),
        id="rotate-from-memory-back-to-memory",
    ),
    pytest.param(
        "create b 1 allot : main 250 b c! b c@ 2* 2* 255 and ;",
        (232,),
        id="byte-arithmetic-wraps-under-a-mask",
    ),
    pytest.param(
        "create b 1 allot : main 250 b c! b c@ 2* 2* ;",
        (1000,),
        id="the-same-arithmetic-without-a-mask-is-a-cell",
    ),
    pytest.param(
        "create buf 4 allot "
        ": main 1 2 3 buf 4 walk drop rot next ;",
        (2, 3, 1),
        id="walk-with-more-values-than-registers",
    ),
    pytest.param(
        "create buf 8 allot "
        ": main buf 8 walk 3 swap c! next 0 8 times buf i + c@ + next ;",
        (24,),
        id="bytes-read-at-base-plus-index",
    ),
    pytest.param(
        "create buf 8 allot "
        ": main 8 times i buf i + c! next buf 7 + c@ buf c@ + ;",
        (7,),
        id="bytes-written-at-base-plus-index",
    ),
    pytest.param(
        ": main 0 10 times 100 i - + next ;",
        (955,),
        id="index-subtracted-from-a-constant",
    ),
    pytest.param(
        ": main 0 300 times 1000 i - 255 and + next ;",
        (SUM_OF_LOW_BYTES,),
        id="index-subtracted-in-a-long-loop",
    ),
    pytest.param(
        ": main 0 3 begin dup 40 < while swap 1+ swap 7 + repeat drop ;",
        (6,),
        id="while-loop-stepping-by-seven",
    ),
    pytest.param(
        "create a 600 allot create b 600 allot "
        ": main 7 a 300 + c! 9 b 300 + c! "
        "0 44 3 times dup a + c@ over b + c@ + rot + swap 256 + next drop ;",
        (16,),
        id="two-arrays-read-at-one-stepping-offset",
    ),
    pytest.param(
        "create f 64 allot "
        ": main f 64 walk 1 swap c! next "
        "0 62 times 63 i - dup f + c@ if swap 1+ swap "
        "dup dup + begin dup 64 < while 0 over f + c! over + repeat drop "
        "then drop next ;",
        (18,),
        id="small-sieve",
    ),
    pytest.param(
        ": main 0 3 begin dup 1024 < while 7 + swap 1+ swap repeat drop ;",
        (146,),
        id="while-below-a-whole-number-of-pages",
    ),
    pytest.param(
        ": main 0 3 begin dup 1000 < while 7 + swap 1+ swap repeat drop ;",
        (143,),
        id="while-below-a-limit-of-two-bytes",
    ),
    pytest.param(
        "create b 1 allot : main 200 b c! b c@ 100 < b c@ 201 < ;",
        (0, 0xFFFF),
        id="comparisons-of-a-byte-kept-as-flags",
    ),
    pytest.param(
        ": main 0 31 times i 1+ times 1+ next next ;",
        (496,),
        id="inner-count-taken-from-the-outer-index",
    ),
    pytest.param(
        ": main 0 1000 300 times swap 3 + swap 1- next - ;",
        (200,),
        id="difference-of-two-loop-values",
    ),
    pytest.param(
        "create w 4 allot "
        ": main 700 w ! 300 w 2 + ! 0 w 2 times dup @ rot swap - swap 2 + next drop ;",
        (0x10000 - 700 - 300 + 0 if False else (0 - 700 - 300) % 0x10000,),
        id="cells-subtracted-while-walking",
    ),
    pytest.param(
        'create s z" education" '
        ": vowel? ( c -- flag ) dup 'a' = if drop -1 exit then dup 'e' = if drop -1 exit then "
        "dup 'i' = if drop -1 exit then dup 'o' = if drop -1 exit then 'u' = ; "
        ": main 0 s begin dup c@ dup while vowel? if swap 1+ swap then 1+ repeat 2drop ;",
        (5,),
        id="flag-word-with-exits-chooses-a-branch",
    ),
    pytest.param(
        ": between? ( n -- flag ) dup 3 < if drop 0 exit then 7 < ; "
        ": main 0 10 times i between? if 1+ then next ;",
        (4,),
        id="flag-word-with-a-false-exit",
    ),
    pytest.param(
        ": done? ( n -- flag ) dup 50 > if drop -1 exit then 13 = ; "
        ": main 0 begin 1+ dup done? until ;",
        (13,),
        id="flag-word-ends-a-loop",
    ),
    pytest.param(
        "create b 3 allot "
        ": f ( n -- flag ) dup 1 = if drop -1 exit then 2 = ; "
        ": main 1 b c! 2 b 1+ c! 3 b 2 + c! b c@ f b 1+ c@ f b 2 + c@ f ;",
        (0xFFFF, 0xFFFF, 0),
        id="flag-word-result-kept-as-a-value",
    ),
    pytest.param(
        ": odd-or-4? ( n -- flag ) dup 4 = if drop -1 exit then 1 and ; "
        ": main 0 6 times i odd-or-4? if 10 + else 1+ then next ;",
        (42,),
        id="flag-word-chooses-between-two-arms",
    ),
    pytest.param(
        ": low? ( n -- flag ) dup 2 = if drop 0 exit then dup 5 = if drop 0 exit then 3 < ; "
        ": main 0 8 times i low? if 1+ then next ;",
        (2,),
        id="flag-word-with-two-false-exits",
    ),
    pytest.param(
        "create b 1 allot "
        ": main 7 b c! 0 b c@ 7 = if 1+ then b c@ 8 = if 2 + then b c@ 7 = if 4 + then ;",
        (5,),
        id="byte-compared-with-constants-in-turn",
    ),
    pytest.param(": main 6 7 * ;", (42,), id="multiply-constants"),
    pytest.param(": main 0 20 times i i * + next ;", (2470,), id="multiply-bytes"),
    pytest.param(
        ": main 0 5 times i 300 + i 1000 + * + next ;",
        (5702,),
        id="multiply-cells",
    ),
    pytest.param(
        ": scale ( n k -- m ) * ; : main 0 4 times i 7 scale + next ;",
        (42,),
        id="multiply-by-a-literal-met-after-inlining",
    ),
    pytest.param(
        ": main 0 10 times i 100 * 7 + i 3 + u/mod + + next ;",
        (559,),
        id="divide-with-remainder",
    ),
    pytest.param(
        ": main 0 30 times i 1000 * 50000 + i 1+ u/ + next ;",
        (54417,),
        id="quotient-alone",
    ),
    pytest.param(
        ": main 0 30 times i 1000 * 50000 + i 1+ umod + next ;",
        (177,),
        id="remainder-alone",
    ),
    pytest.param(
        "create b 2 allot : main 200 b c! 7 b 1+ c! b c@ b 1+ c@ u/mod ;",
        (4, 28),
        id="divide-bytes",
    ),
    pytest.param(
        ": main 0 3 times 60000 i + 40000 i + u/mod + + next ;",
        (60003,),
        id="divide-by-a-large-divisor",
    ),
    pytest.param(
        ": main 0 20 times i 2500 * 9 + 300 i + u/mod + + next ;",
        (4449,),
        id="divide-cells",
    ),
    pytest.param(
        ": main 0 10 times i 1000 * 8 u/ + next ;",
        (5625,),
        id="divide-by-a-power-of-two",
    ),
    pytest.param(
        ": main 0 10 times i 7 * 8 umod + next ;",
        (35,),
        id="remainder-of-a-power-of-two",
    ),
    pytest.param(
        "create b 2 allot : main 1234 b ! b @ 1 u/mod ;",
        (0, 1234),
        id="divide-by-one",
    ),
    pytest.param(
        "create w 4 allot : main 50000 w ! 3000 w 2 + ! w @ w 2 + @ um* ;",
        (53632, 2288),
        id="multiply-to-a-double",
    ),
    pytest.param(
        "create b 1 allot : main 49 b c! b c@ 1000 um* ;",
        (49000, 0),
        id="multiply-to-a-double-that-fits-a-cell",
    ),
    pytest.param(
        "create w 2 allot : main 50000 w ! w @ 75 um* ;",
        (14448, 57),
        id="multiply-a-cell-by-a-constant-below-256-to-a-double",
    ),
    pytest.param(
        "create w 2 allot : main 50000 w ! 255 w @ um* ;",
        (36016, 194),
        id="multiply-a-constant-below-256-by-a-cell-to-a-double",
    ),
    pytest.param(
        "create b 1 allot create w 2 allot : main 200 b c! 65535 w ! b c@ w @ um* ;",
        (65336, 199),
        id="multiply-a-byte-by-a-cell-to-a-double",
    ),
    pytest.param(
        "create b 1 allot create w 2 allot : main 200 b c! 65535 w ! w @ b c@ um* ;",
        (65336, 199),
        id="multiply-a-cell-by-a-byte-to-a-double",
    ),
    pytest.param(
        "create b 1 allot : main 177 b c! b c@ 63 and 1000 um* ;",
        (49000, 0),
        id="multiply-to-a-double-proven-to-fit-a-cell",
    ),
    pytest.param(": main 1 2 3 4 2swap ;", (3, 4, 1, 2), id="2swap"),
    pytest.param(": main 1 2 3 4 2over ;", (1, 2, 3, 4, 1, 2), id="2over"),
    pytest.param(": main $ffff 1 1 0 d+ ;", (0, 2), id="double-add-of-constants"),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main $ffff 1 1 0 set get d+ ;",
        (0, 2),
        id="double-add-carries-into-the-high-cell",
    ),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main $1234 5 $0100 7 set get d+ ;",
        (0x1334, 12),
        id="double-add-without-a-carry",
    ),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main $ffff $ffff 2 0 set get d+ ;",
        (1, 0),
        id="double-add-wraps",
    ),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main 0 2 1 0 set get d- ;",
        (0xFFFF, 1),
        id="double-subtract-borrows-from-the-high-cell",
    ),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main 5 5 3 2 set get d- ;",
        (2, 3),
        id="double-subtract-without-a-borrow",
    ),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main 0 0 1 0 set get d- ;",
        (0xFFFF, 0xFFFF),
        id="double-subtract-wraps",
    ),
    pytest.param(
        ": main 1 0 1 0 40 times 2swap 2over d+ next 2swap 2drop ;",
        (3128, 4088),
        id="double-fibonacci",
    ),
    pytest.param(
        ": main 0 0 50 times i 1000 um* d+ next ;",
        (45352, 18),
        id="double-total-of-products-that-fit-a-cell",
    ),
    pytest.param(
        ": main 0 0 4 times 50000 i + 3000 um* d+ next ;",
        (35920, 9155),
        id="double-total-of-double-products",
    ),
    pytest.param(
        ": main $ffff $ffff 30 times 40000 0 d- next ;",
        (45183, 65517),
        id="double-countdown",
    ),
    pytest.param(
        ": main 0 0 300 times 255 0 d+ next ;",
        (10964, 1),
        id="double-total-of-bytes",
    ),
    pytest.param("10 constant ten : main ten ten + ;", (20,), id="constant"),
    pytest.param("-1 constant true : main true ;", (0xFFFF,), id="negative-constant"),
    pytest.param("variable v : main 7 v ! v @ 1+ ;", (8,), id="variable"),
    pytest.param(
        "4 constant n create buf n allot 9 c, : main buf n + c@ ;",
        (9,),
        id="constant-sizes-data",
    ),
    pytest.param("create b 2 allot : main 5 b ! b @ negate ;", (65531,), id="negate"),
    pytest.param("create b 2 allot : main 5 b ! b @ cells  0 cells ;", (10, 0), id="cells"),
    pytest.param("cells: t 7 8 9 ; : main t cell+ @  t cell+ cell+ @ ;", (8, 9), id="cell-plus"),
    pytest.param("cells: t 7 8 9 ; : main t 2 cells + @ ;", (9,), id="cells-index-a-table"),
    pytest.param("create b 2 allot : main 5 b ! b @ 3 min  b @ 9 min ;", (3, 5), id="min"),
    pytest.param("create b 2 allot : main 5 b ! b @ 3 max  b @ 9 max ;", (5, 9), id="max"),
    pytest.param("create b 2 allot : main -5 b ! b @ 3 min  b @ 3 max ;", (65531, 3), id="min-max-are-signed"),
    pytest.param("create b 2 allot : main 4 b ! b @ dup min  b @ dup max ;", (4, 4), id="min-max-of-equals"),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main -9 9 pair abs swap abs ;",
        (9, 9),
        id="abs",
    ),
    pytest.param("create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main 7 2 pair /mod ;", (1, 3), id="signed-divide"),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main -7 2 pair /mod ;",
        (65535, 65533),
        id="signed-divide-negative-dividend",
    ),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main 7 -2 pair /mod ;",
        (1, 65533),
        id="signed-divide-negative-divisor",
    ),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main -7 -2 pair /mod ;",
        (65535, 3),
        id="signed-divide-both-negative",
    ),
    pytest.param("create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main -100 7 pair / ;", (65522,), id="signed-quotient"),
    pytest.param("create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main -100 7 pair mod ;", (65534,), id="signed-remainder"),
    pytest.param("create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main $8001 1 pair d2* ;", (2, 3), id="double-twice"),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main 1 2 1 2 set get d= ;",
        (0xFFFF,),
        id="doubles-equal",
    ),
    pytest.param(
        "create v 8 allot : set ( a b c d -- ) v 6 + ! v 4 + ! v 2 + ! v ! ; : get ( -- a b c d ) v @ v 2 + @ v 4 + @ v 6 + @ ; : main 1 2 1 3 set get d= 1 2 0 2 set get d= ;",
        (0, 0),
        id="doubles-differ-in-either-cell",
    ),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main 100 7 pair 2dup u/ rot rot 2dup u/ rot rot umod ;",
        (14, 14, 2),
        id="same-division-written-twice",
    ),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main 100 7 pair 2dup umod rot rot 2dup u/ rot rot umod ;",
        (2, 14, 2),
        id="same-remainder-written-twice",
    ),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; : main 50000 3000 pair 2dup um* 2swap um* d+ ;",
        (41728, 4577),
        id="same-double-product-written-twice",
    ),
    pytest.param(
        "create w 4 allot : pair ( a b -- a b ) w 2 + ! w ! w @ w 2 + @ ; "
        ": main 50000 3000 pair 2dup * rot rot um* + + ;",
        (44016,),
        id="product-beside-its-double",
    ),
    pytest.param(
        "create w 4 allot create b 1 allot "
        ": main $ffff w ! $ffff w 2 + ! 7 b c! b c@ 3 + w ! b c@ w 2 + ! w @ w 2 + @ ;",
        (10, 7),
        id="byte-stored-as-a-cell-clears-the-high-byte",
    ),
    pytest.param(
        "create t 40 allot "
        ": main t 8 times i 3 * over ! 5 + next drop  0 t 8 times dup @ rot + swap 5 + next drop ;",
        (84,),
        id="bytes-stored-as-cells-through-a-stepped-pointer",
    ),
    pytest.param(
        "create t 40 allot "
        ": main t 8 times i 300 + over !  i 7 * over 2 + !  5 + next drop "
        "0 t 8 times dup @ over 2 + @ + rot + swap 5 + next drop ;",
        (2624,),
        id="two-cells-a-record-through-a-stepped-pointer",
    ),
    pytest.param(
        "create t 16 allot "
        ": main t 8 times i over ! 2 + next drop "
        "t 8 times dup @ 1+ over ! 2 + next drop "
        "0 t 8 times dup @ rot + swap 2 + next drop ;",
        (36,),
        id="cells-fetched-and-stored-back-through-one-pointer",
    ),
    pytest.param(
        "create t 12 allot "
        ": main 500 t ! 20 t 2 + ! 3 t 4 + ! "
        "t dup @ over 2 + @ + over 4 + @ + swap 6 + ! t 6 + @ ;",
        (523,),
        id="several-cells-of-one-record-added-and-stored",
    ),
    pytest.param(
        "create b 1 allot : main 5 b c! b c@ 4 times 100 i 3 + u/ + next ;",
        (99,),
        id="division-by-the-index-of-a-short-loop",
    ),
    pytest.param(
        "create b 1 allot : main $a5 b c! b c@ 8 times dup $80 and if 2* 7 xor else 2* then 255 and next ;",
        (114,),
        id="eight-conditional-shifts",
    ),
    pytest.param(
        "create b 1 allot : main $5b b c! b c@ 3 times 2 times rol8 7 xor next rol8 next ;",
        (176,),
        id="short-loop-inside-a-short-loop",
    ),
    pytest.param(
        "vector op ( a b -- c ) : plus ( a b -- c ) + ; : minus ( a b -- c ) - ; : main plus is op 5 3 op minus is op 5 3 op ;",
        (8, 2),
        id="vector-retargeted-between-calls",
    ),
    pytest.param(
        "variable n vector tick ( -- ) "
        ": up ( -- ) n @ 1+ n ! ; : down ( -- ) n @ 1- n ! ; "
        ": main up is tick 3 times tick next down is tick tick n @ ;",
        (2,),
        id="vector-called-in-a-loop",
    ),
    pytest.param(
        "vector step ( n -- n ) "
        ": second ( n -- n ) 100 + ; : first ( n -- n ) 1+ second is step ; "
        ": main first is step 0 step step step ;",
        (201,),
        id="vector-retargeted-by-the-word-it-leads-to",
    ),
    pytest.param("vector nop ( -- ) : main nop 7 ;", (7,), id="vector-never-set-returns-at-once"),
    pytest.param(
        "vector f ( n -- n ) "
        ": fact ( n -- n ) dup 2 < if drop 1 exit then dup 1- fact * ; "
        ": main fact is f 5 f ;",
        (120,),
        id="vector-to-a-recursive-word",
    ),
    pytest.param(
        "vector op ( a b -- c ) : plus ( a b -- c ) + ; : minus ( a b -- c ) - ; : main plus is op 1 2 plus 3 4 op + ;",
        (10,),
        id="word-reached-both-directly-and-through-a-vector",
    ),
    pytest.param(
        "vector three ( -- a b c ) : abc ( -- a b c ) 1 2 3 ; "
        "vector sum3 ( a b c -- s ) : add3 ( a b c -- s ) + + ; "
        ": main abc is three add3 is sum3 three sum3 ;",
        (6,),
        id="vector-passing-three-values-each-way",
    ),
    pytest.param(
        "create t 16 allot "
        ": main 8 times i 3 * t i 2* + ! next 0 8 times t i 2* + @ + next ;",
        (84,),
        id="cells-reached-by-a-doubled-index",
    ),
    pytest.param(
        "create p 20 allot "
        ": main 4 times i p i 5 * + ! i 7 + p i 5 * + 4 + c! next "
        "0 4 times p i 5 * + @ p i 5 * + 4 + c@ + + next ;",
        (40,),
        id="records-reached-by-an-index-times-their-size",
    ),
    pytest.param(
        "create t 16 allot "
        ": main 0 0 begin dup 8 < while dup 2* t + over swap ! swap over 3 * + swap 1+ repeat "
        "drop t 6 + @ + ;",
        (87,),
        id="index-scaled-before-it-is-stepped",
    ),
    pytest.param(
        "create n 6 , create t 16 allot : main n @ times i t i 2* + ! next t 10 + @ ;",
        (5,),
        id="doubled-index-under-a-count-read-from-memory",
    ),
    pytest.param(
        ": main 0 0 begin dup 16 < while dup 3 * rot + swap 2 + repeat drop ;",
        (168,),
        id="index-stepped-by-two-and-tripled",
    ),
]
