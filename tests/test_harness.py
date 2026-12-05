import pytest

from zf80.harness import (
    PortWrite,
    TickBudgetExceeded,
    kernel_ticks,
    run_image,
)

ORG = 0x8000
SCRATCH = 0x9000
RET = b"\xc9"
RET_TICKS = 10

LD_B_10_DJNZ_SELF = b"\x06\x0a\x10\xfe"
LD_A_2A_STORE_AT_SCRATCH = b"\x3e\x2a\x32\x00\x90"


def run_code(code, **options):
    return run_image(code + RET, ORG, **options)


@pytest.mark.parametrize(
    ("code", "expected_ticks"),
    [
        pytest.param(b"", 0, id="nothing"),
        pytest.param(b"\x00", 4, id="nop"),
        pytest.param(b"\x3e\x05", 7, id="ld-a-n"),
        pytest.param(b"\x21\x00\x90\x36\x2a", 20, id="ld-hl-nn_ld-(hl)-n"),
        pytest.param(b"\xc5\xc1", 21, id="push-bc_pop-bc"),
        pytest.param(b"\xaf\x28\x00", 16, id="xor-a_jr-z-taken"),
        pytest.param(b"\xf6\x01\x28\x00", 14, id="or-1_jr-z-not-taken"),
        pytest.param(LD_B_10_DJNZ_SELF, 132, id="ld-b-10_djnz-self"),
        pytest.param(b"\xdd\x26\x07", 11, id="ld-ixh-n-undocumented"),
        pytest.param(
            b"\x21\x00\x90\x11\x00\x91\x01\x03\x00\xed\xb0",
            88,
            id="ldir-3-bytes",
        ),
    ],
)
def test_run_image_counts_t_states(code, expected_ticks):
    run = run_code(code)

    assert run.ticks == expected_ticks + RET_TICKS, (
        "run_image should count every T-state from entry to the exit trap"
    )


@pytest.mark.parametrize(
    ("code", "register", "expected"),
    [
        pytest.param(b"\x3e\x56", "a", 0x56, id="a"),
        pytest.param(b"\x01\xef\xbe", "bc", 0xBEEF, id="bc"),
        pytest.param(b"\x11\x0d\xf0", "de", 0xF00D, id="de"),
        pytest.param(b"\x21\x34\x12", "hl", 0x1234, id="hl"),
        pytest.param(b"\xdd\x21\xcd\xab", "ix", 0xABCD, id="ix"),
        pytest.param(b"\xfd\x21\x21\x43", "iy", 0x4321, id="iy"),
        pytest.param(b"\xd9\x21\x55\xaa\xd9", "alt_hl", 0xAA55, id="alt-hl"),
        pytest.param(b"\xd9\x01\x22\x11\xd9", "alt_bc", 0x1122, id="alt-bc"),
    ],
)
def test_run_image_exposes_registers_at_exit(code, register, expected):
    run = run_code(code)

    assert getattr(run.registers, register) == expected, (
        f"run_image should report {register} as the program left it"
    )


@pytest.mark.parametrize(
    ("code", "reader", "expected"),
    [
        pytest.param(LD_A_2A_STORE_AT_SCRATCH, "byte", 0x2A, id="byte"),
        pytest.param(b"\x21\xfe\xca\x22\x00\x90", "word", 0xCAFE, id="word"),
    ],
)
def test_run_exposes_memory_at_exit(code, reader, expected):
    run = run_code(code)

    assert getattr(run, reader)(SCRATCH) == expected, (
        f"Run.{reader} should read what the program stored"
    )


def test_runs_do_not_share_memory():
    run_code(LD_A_2A_STORE_AT_SCRATCH)

    untouched = run_code(b"")

    assert untouched.byte(SCRATCH) == 0, (
        "run_image should start every run from a blank machine"
    )


@pytest.mark.parametrize(
    ("code", "expected_writes"),
    [
        pytest.param(b"\x00", (), id="no-out"),
        pytest.param(
            b"\x3e\x07\xd3\xfe",
            (PortWrite(port=0x07FE, value=0x07),),
            id="out-(n)-a",
        ),
        pytest.param(
            b"\x01\x34\x12\x3e\x09\xed\x79\x3c\xed\x79",
            (
                PortWrite(port=0x1234, value=0x09),
                PortWrite(port=0x1234, value=0x0A),
            ),
            id="out-(c)-a-twice",
        ),
    ],
)
def test_run_image_records_port_writes_in_order(code, expected_writes):
    run = run_code(code)

    assert run.port_writes == expected_writes, (
        "run_image should record every port write with its full 16-bit port"
    )


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        pytest.param({}, 0xFF, id="default-floating-bus"),
        pytest.param({"port_input": lambda port: 0x5A}, 0x5A, id="constant"),
        pytest.param(
            {"port_input": lambda port: port & 0xFF},
            0xFE,
            id="depends-on-port",
        ),
    ],
)
def test_run_image_feeds_port_reads(options, expected):
    in_a_from_fe = b"\xdb\xfe"

    run = run_code(in_a_from_fe, **options)

    assert run.registers.a == expected, (
        "run_image should answer port reads from port_input"
    )


def test_run_image_starts_at_entry_when_given():
    ret_then_ld_a_1 = RET + b"\x3e\x01"

    run = run_code(ret_then_ld_a_1, entry=ORG + 1)

    assert (run.registers.a, run.ticks) == (1, 7 + RET_TICKS), (
        "run_image should begin execution at entry, not at org"
    )


@pytest.mark.parametrize(
    ("stack_top", "expected_sp"),
    [
        pytest.param(None, 0x0000, id="default-top-of-memory"),
        pytest.param(0xC000, 0xC000, id="explicit"),
    ],
)
def test_run_image_returns_with_an_empty_stack(stack_top, expected_sp):
    options = {} if stack_top is None else {"stack_top": stack_top}

    run = run_code(b"\xc5\xc1", **options)

    assert run.registers.sp == expected_sp, (
        "run_image should leave sp at stack_top once the program returns"
    )


def test_run_image_stops_runaway_programs():
    jr_self = b"\x18\xfe"

    with pytest.raises(TickBudgetExceeded, match="1000"):
        run_code(jr_self, tick_budget=1000)


@pytest.mark.parametrize(
    ("org", "size"),
    [
        pytest.param(0xFFFF, 2, id="one-byte-over"),
        pytest.param(0x8000, 0x8001, id="large-image"),
        pytest.param(0x10000, 1, id="org-outside-memory"),
        pytest.param(-1, 1, id="negative-org"),
    ],
)
def test_run_image_rejects_images_outside_memory(org, size):
    with pytest.raises(ValueError, match="does not fit"):
        run_image(bytes(size), org)


@pytest.mark.parametrize(
    ("kernel", "expected_ticks"),
    [
        pytest.param(b"", 0, id="empty-kernel"),
        pytest.param(b"\x00", 4, id="nop"),
        pytest.param(LD_B_10_DJNZ_SELF, 132, id="djnz-loop"),
    ],
)
def test_kernel_ticks_subtracts_the_empty_kernel_run(kernel, expected_ticks):
    startup = b"\x21\x00\x90"

    with_kernel = run_code(startup + kernel)
    without_kernel = run_code(startup)

    assert kernel_ticks(with_kernel, without_kernel) == expected_ticks, (
        "kernel_ticks should leave only the kernel's own T-states"
    )
