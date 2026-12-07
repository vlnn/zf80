import pytest

from zf80.harness import run_image
from zf80.instructions import WINDOW, Label, assemble, instruction
from zf80.machines import MACHINES, SCORPION, SPECTRUM_48K, SPECTRUM_128K

ORG = 0x8000
PAGED = [SPECTRUM_128K, SCORPION]
EVERY_PAGE = [
    pytest.param(machine, page, id=f"{machine.name}-page-{page}")
    for machine in PAGED
    for page in range(machine.pages)
]


def paging_in(machine, page, then=()):
    return assemble(
        [
            instruction("LD BC,nn", 0x1111),
            instruction("LD DE,nn", 0x2222),
            instruction("LD HL,nn", 0x3333),
            instruction("LD A,n", page),
            instruction("CALL nn", "page-in"),
            *then,
            instruction("RET"),
            Label("page-in"),
            *machine.page_in(),
            instruction("RET"),
        ],
        ORG,
    )


def test_machines_are_the_three_the_design_names():
    assert sorted(MACHINES) == ["128k", "48k", "scorpion"], (
        "zf80 should build for the 48K, the 128K and the Scorpion ZS-256"
    )


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        pytest.param(SPECTRUM_48K, (), id="48k-has-no-pages"),
        pytest.param(SPECTRUM_128K, (0, 1, 3, 4, 6, 7), id="128k"),
        pytest.param(SCORPION, (0, 1, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15), id="scorpion"),
    ],
)
def test_bank_pages_leave_out_the_pages_that_are_always_in_memory(machine, expected):
    assert machine.bank_pages == expected, (
        "pages 5 and 2 sit at #4000 and #8000 for good, so code is never banked there"
    )


@pytest.mark.parametrize(
    ("machine", "page", "expected"),
    [
        pytest.param(SPECTRUM_128K, 0, {0x7FFD: 0x10}, id="128k-page-0"),
        pytest.param(SPECTRUM_128K, 3, {0x7FFD: 0x13}, id="128k-page-3"),
        pytest.param(SCORPION, 3, {0x1FFD: 0x00, 0x7FFD: 0x13}, id="scorpion-low-page"),
        pytest.param(SCORPION, 11, {0x1FFD: 0x10, 0x7FFD: 0x13}, id="scorpion-high-page"),
    ],
)
def test_port_values_put_the_page_bits_where_each_port_wants_them(machine, page, expected):
    assert machine.port_values(page) == expected, (
        "the low three bits of the page go to #7FFD with the 48K ROM selected; "
        "the Scorpion's fourth bit goes to bit 4 of #1FFD"
    )


@pytest.mark.parametrize(("machine", "page"), EVERY_PAGE)
def test_page_in_brings_the_page_in_a_into_the_window(machine, page):
    assembly = paging_in(machine, page)

    run = run_image(assembly.image, ORG, machine=machine)

    assert run.page == page, f"page_in with A={page} should leave page {page} in the window"


@pytest.mark.parametrize("machine", PAGED, ids=lambda machine: machine.name)
def test_page_in_keeps_bc_de_and_hl(machine):
    assembly = paging_in(machine, machine.pages - 1)

    registers = run_image(assembly.image, ORG, machine=machine).registers

    assert (registers.bc, registers.de, registers.hl) == (0x1111, 0x2222, 0x3333), (
        "page_in should change nothing but A and the flags, because the "
        "registers carry a call's arguments through it"
    )


@pytest.mark.parametrize("machine", PAGED, ids=lambda machine: machine.name)
def test_the_window_shows_what_was_put_in_the_page(machine):
    page = machine.bank_pages[-1]
    read = [instruction("LD A,(nn)", WINDOW), instruction("LD L,A"), instruction("LD H,n", 0)]
    assembly = paging_in(machine, page, then=read)

    run = run_image(assembly.image, ORG, machine=machine, banks={page: b"\x5a", 0: b"\x11"})

    assert run.registers.hl == 0x5A, (
        "once a page is in the window, reading #C000 should give that page's first byte"
    )


@pytest.mark.parametrize("machine", PAGED, ids=lambda machine: machine.name)
def test_a_write_to_the_window_stays_in_the_page_that_was_there(machine):
    write_then_leave = [
        instruction("LD A,n", 0x77),
        instruction("LD (nn),A", WINDOW),
        instruction("LD A,n", 0),
        instruction("CALL nn", "page-in"),
        instruction("LD A,(nn)", WINDOW),
        instruction("LD L,A"),
        instruction("LD H,n", 0),
    ]
    assembly = paging_in(machine, 1, then=write_then_leave)

    run = run_image(assembly.image, ORG, machine=machine, banks={0: b"\x11"})

    assert (run.registers.hl, run.pages[1][0], run.page) == (0x11, 0x77, 0), (
        "a byte written while page 1 is in the window should stay in page 1 "
        "and not show once page 0 is back"
    )


def test_a_machine_without_paging_ignores_port_writes():
    assembly = paging_in(SPECTRUM_128K, 3)

    assert run_image(assembly.image, ORG, machine=SPECTRUM_48K).page == 0, (
        "on the 48K a write to #7FFD should page nothing"
    )


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        pytest.param(SPECTRUM_128K, (0, 4, 6, 1, 3, 7), id="128k"),
        pytest.param(SCORPION, SCORPION.bank_pages, id="scorpion"),
        pytest.param(SPECTRUM_48K, (), id="48k"),
    ],
)
def test_pages_are_filled_with_those_that_run_at_full_speed_first(machine, expected):
    assert machine.pages_to_fill == expected, (
        "code should go to the pages the ULA does not slow down before the "
        "odd pages of a 128K, which it does"
    )
