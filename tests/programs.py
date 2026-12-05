import pytest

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
]
