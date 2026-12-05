import pytest

from zf80.compiler import compile_source
from zf80.harness import run_for, run_image
from zf80.instructions import WINDOW
from zf80.levels import LEVELS
from zf80.machines import MACHINES, SCORPION, SPECTRUM_48K, SPECTRUM_128K

ALL = [SPECTRUM_48K, SPECTRUM_128K, SCORPION]
HANDLER = "interrupt handler"
COUNTER = "frame counter"
BORDER = 0xFE
HALT_STEP = 4
TWO_SYNCS = ": main ( -- n ) sync sync frames ;"
SHOWS_FRAMES = ": main ( -- ) begin sync frames $fe p! again ;"


def ran(source, machine=SPECTRUM_48K, level="2"):
    assembly = compile_source(source, machine=machine, level=LEVELS[level])
    run = run_image(assembly.image, assembly.org, machine=machine, banks=assembly.banks)
    return assembly, run


def left(source, machine=SPECTRUM_48K, level="2"):
    assembly, run = ran(source, machine, level)
    return run.word(assembly.symbols["slot:main.r0"])


@pytest.mark.parametrize(
    ("machine", "frame", "line", "table", "jump"),
    [
        pytest.param(SPECTRUM_48K, 69_888, 224, 0xFE00, 0xFDFD, id="48k"),
        pytest.param(SPECTRUM_128K, 70_908, 228, 0xBE00, 0xBDBD, id="128k"),
        pytest.param(SCORPION, 69_888, 224, 0xBE00, 0xBDBD, id="scorpion"),
    ],
)
def test_machine_says_how_long_a_frame_is_and_where_the_interrupt_goes(machine, frame, line, table, jump):
    assert (
        machine.frame_ticks,
        machine.line_ticks,
        machine.interrupt_table,
        machine.interrupt_jump,
    ) == (frame, line, table, jump), (
        "a machine should give its frame and line in T-states, and a vector "
        "table below the stack's last page with the jump just under it"
    )


@pytest.mark.parametrize("machine", ALL, ids=lambda m: m.name)
def test_frames_is_zero_before_any_frame_has_passed(machine):
    assert left(": main ( -- n ) frames ;", machine) == 0, (
        "the frame counter should start at zero"
    )


@pytest.mark.parametrize("level", sorted(LEVELS))
@pytest.mark.parametrize("machine", ALL, ids=lambda m: m.name)
def test_sync_waits_for_the_next_frame_and_the_counter_counts_them(machine, level):
    assembly, run = ran(TWO_SYNCS, machine, level)

    assert (
        run.word(assembly.symbols["slot:main.r0"]),
        2 * machine.frame_ticks <= run.ticks < 2 * machine.frame_ticks + 400,
    ) == (2, True), (
        "two SYNCs should return just after the second frame interrupt, "
        "with two frames counted"
    )


@pytest.mark.parametrize("machine", ALL, ids=lambda m: m.name)
def test_endless_main_in_step_with_the_frame_writes_once_a_frame(machine):
    assembly = compile_source(SHOWS_FRAMES, machine=machine)
    run = run_for(assembly.image, assembly.org, 5 * machine.frame_ticks + 1000, machine=machine)
    writes = [(w.port, w.value) for w in run.port_writes]
    times = [w.tick for w in run.port_writes]
    late = [time - (n + 1) * machine.frame_ticks for n, time in enumerate(times)]

    assert (writes, max(late) - min(late) < HALT_STEP, min(late) >= 0) == (
        [(BORDER, n) for n in range(1, 6)],
        True,
        True,
    ), (
        "a loop that waits for each frame should write the frame's number "
        "once a frame, each write the same time after its interrupt give or "
        "take the four T-states a halted processor steps in"
    )


def test_program_without_sync_or_frames_carries_no_interrupt_code():
    symbols = compile_source(": main 1 2 + ;").symbols

    assert [name for name in symbols if name in (HANDLER, COUNTER)] == [], (
        "the handler, its counter and the code that installs them should be "
        "there only for a program that asks about frames"
    )


@pytest.mark.parametrize("machine", ALL, ids=lambda m: m.name)
def test_interrupt_handler_and_counter_are_in_memory_that_is_always_there(machine):
    assembly = compile_source(TWO_SYNCS, machine=machine)
    limit = machine.interrupt_jump

    assert (
        assembly.symbols[HANDLER] < limit,
        assembly.symbols[COUNTER] < limit,
        HANDLER in assembly.pages or COUNTER in assembly.pages,
    ) == (True, True, False), (
        "the handler has to be reachable whatever page is in the window"
    )


@pytest.mark.parametrize("machine", ALL, ids=lambda m: m.name)
def test_startup_fills_the_vector_table_and_plants_the_jump(machine):
    assembly, run = ran(TWO_SYNCS, machine)
    table, jump = machine.interrupt_table, machine.interrupt_jump
    byte = jump & 0xFF

    assert (
        set(run.memory[table : table + 257]),
        run.memory[jump],
        run.word(jump + 1),
    ) == ({byte}, 0xC3, assembly.symbols[HANDLER]), (
        "all 257 entries of the table should hold the same byte, and at the "
        "address made of that byte twice a JP to the handler"
    )


@pytest.mark.parametrize("bus", [0x00, 0x7F, 0xFE, 0xFF])
def test_any_byte_on_the_bus_leads_to_the_handler(bus):
    assembly = compile_source(TWO_SYNCS)
    run = run_image(assembly.image, assembly.org, interrupt_bus=bus)

    assert run.word(assembly.symbols["slot:main.r0"]) == 2, (
        "whatever the hardware puts on the bus at the interrupt, the table "
        "should send it to the handler"
    )


def test_sync_in_a_word_placed_in_a_page_still_finds_the_handler():
    source = ": wait ( n -- n ) sync 1+ ; bank 1 : main ( -- n ) 5 wait wait frames + ;"
    assembly, run = ran(source, SPECTRUM_128K)

    assert run.word(assembly.symbols["slot:main.r0"]) == 9, (
        "the frame interrupt should be served while page 1 is in the window: "
        "5 + 1 + 1 and two frames counted"
    )


def test_frames_can_be_waited_on_without_sync():
    source = ": main ( -- n ) begin frames 3 < while repeat frames ;"

    assert left(source) == 3, (
        "a loop that only reads the counter should see it change under it"
    )


def test_values_live_across_sync_survive_it():
    source = "create b 7 , : main ( -- n ) b @ dup 3 * swap sync + sync b @ + ;"

    assert left(source) == 35, "7 * 3 + 7 + 7 should come through two SYNCs"


def test_resident_memory_has_to_end_below_the_interrupt_jump():
    source = TWO_SYNCS
    org = SPECTRUM_48K.interrupt_jump - 8

    with pytest.raises(ValueError, match="interrupt"):
        compile_source(source, org=org)


def test_kernel_style_program_is_not_slowed_by_the_frame_interrupt():
    source = "create b 1 , : main ( -- n ) 0 250 times 250 times b @ + next next ;"
    assembly, run = ran(source)

    assert (run.word(assembly.symbols["slot:main.r0"]), run.ticks > 2 * 69_888) == (62_500, True), (
        "a program that never enables interrupts should run through frame "
        "boundaries untouched"
    )


@pytest.mark.parametrize(
    ("machine", "expected"),
    [
        pytest.param(SPECTRUM_48K, 38 * 224, id="48k"),
        pytest.param(SPECTRUM_128K, 38 * 228, id="128k"),
        pytest.param(SCORPION, 38 * 224, id="scorpion"),
    ],
)
def test_lines_gives_the_t_states_of_that_many_scan_lines_on_the_machine(machine, expected):
    assert left(": main ( -- t ) 38 lines ;", machine) == expected, (
        "LINES should multiply by the machine's T-states per scan line"
    )


def test_lines_of_a_number_read_at_run_time_is_still_multiplied():
    assert left("create n 3 , : main ( -- t ) n @ lines ;") == 3 * 224, (
        "LINES should also take a count that is not known when compiling"
    )


def test_lines_of_a_constant_costs_nothing_when_the_program_runs():
    with_lines, plain = (ran(source)[1].ticks for source in (": main 38 lines ;", ": main 8512 ;"))

    assert with_lines == plain, "38 LINES should be the constant 8512 in the code"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("variable lines : main ( -- n ) 3 lines ! lines @ ;", 3, id="a-variable-called-lines"),
        pytest.param(
            "vector pause ( -- ) : nothing ( -- ) ; : main ( -- n ) nothing is pause pause 7 ;",
            7,
            id="a-vector-called-pause",
        ),
        pytest.param(": frames ( -- n ) 42 ; : main ( -- n ) frames ;", 42, id="a-word-called-frames"),
        pytest.param(": sync ( n -- m ) 1+ ; : main ( -- n ) 5 sync ;", 6, id="a-word-called-sync"),
        pytest.param("create p! 9 c, : main ( -- n ) p! c@ ;", 9, id="data-called-like-the-port-store"),
    ],
)
def test_a_program_that_has_its_own_name_for_a_machine_word_means_its_own(source, expected):
    assert left(source) == expected, (
        "the words for ports, frames and pauses are not reserved: a "
        "program's own word, data or vector of that name takes their place"
    )
