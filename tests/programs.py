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
]
