from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields

from z80 import Z80Machine

from zf80.instructions import PAGE_SIZE, WINDOW, location
from zf80.machines import PAGE_AT_START, SPECTRUM_48K, Machine

MEMORY_SIZE = 0x10000
EXIT_TRAP = 0x0000
DEFAULT_STACK_TOP = MEMORY_SIZE
DEFAULT_TICK_BUDGET = 100_000_000
DEFAULT_INSTRUCTION_BUDGET = 2_000_000
FLOATING_BUS = 0xFF
# The emulator's own frame, round which it counts T-states.
EMULATOR_FRAME = 100_000

PortInput = Callable[[int], int]


class TickBudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True)
class Registers:
    af: int
    bc: int
    de: int
    hl: int
    ix: int
    iy: int
    sp: int
    pc: int
    alt_af: int
    alt_bc: int
    alt_de: int
    alt_hl: int

    @property
    def a(self) -> int:
        return self.af >> 8

    @property
    def f(self) -> int:
        return self.af & 0xFF


@dataclass(frozen=True)
class PortWrite:
    """`tick` is the T-state of the run at which the write reached the port.
    Two writes of the same value to the same port are equal whenever made."""

    port: int
    value: int
    tick: int = field(default=0, compare=False)


@dataclass(frozen=True)
class Run:
    """`page` is the RAM page left in the window and `pages` what every page
    holds; both stay empty on a machine without paging."""

    ticks: int
    registers: Registers
    memory: bytes
    port_writes: tuple[PortWrite, ...]
    page: int = PAGE_AT_START
    pages: dict[int, bytes] = field(default_factory=dict)

    def byte(self, address: int) -> int:
        return self.memory[address]

    def word(self, address: int) -> int:
        return int.from_bytes(self.memory[address : address + 2], "little")


def floating_bus(port: int) -> int:
    return FLOATING_BUS


def run_image(
    image: bytes,
    org: int,
    *,
    entry: int | None = None,
    stack_top: int | None = None,
    tick_budget: int = DEFAULT_TICK_BUDGET,
    port_input: PortInput = floating_bus,
    machine: Machine = SPECTRUM_48K,
    banks: Mapping[int, bytes] | None = None,
    interrupt_bus: int = FLOATING_BUS,
) -> Run:
    """Runs an image until it returns. On a machine with paging the stack
    starts below the window, since what is in the window comes and goes.
    The frame interrupt comes round as on the machine; a program that
    never enables interrupts does not notice."""
    started = _started(image, org, entry, stack_top, tick_budget, port_input, machine, banks)
    started.cpu.set_get_int_vector_callback(lambda: interrupt_bus)
    started.run()
    if started.cpu.pc != EXIT_TRAP:
        raise TickBudgetExceeded(
            f"program did not reach the exit trap within {tick_budget} T-states"
        )
    return started.so_far()


def run_for(
    image: bytes,
    org: int,
    ticks: int,
    *,
    entry: int | None = None,
    stack_top: int | None = None,
    port_input: PortInput = floating_bus,
    machine: Machine = SPECTRUM_48K,
    banks: Mapping[int, bytes] | None = None,
) -> Run:
    """Runs an image for `ticks` T-states and hands back how things stand,
    which is the way to look at a program that never returns. It stops with
    the instruction that reaches the count, or earlier if the program
    returns; the T-states of a run that was stopped are the count."""
    started = _started(image, org, entry, stack_top, ticks, port_input, machine, banks)
    started.run()
    return started.so_far()


@dataclass
class _Started:
    """A machine set up to run an image, with the T-states the run may take.

    The emulator counts T-states round a frame of its own. Reading that
    count after every stretch gives the exact time, also past the
    instruction that used up a stretch."""

    cpu: Z80Machine
    paging: "_Paging"
    budget: int
    frame_ticks: int
    port_writes: list[PortWrite] = field(default_factory=list)
    elapsed: int = 0
    seen: int = 0

    def now(self) -> int:
        """T-states since the run began, exact also inside an instruction."""
        return self.elapsed + (self.cpu.frame_tick - self.seen) % EMULATOR_FRAME

    def run(self) -> None:
        """Runs to the exit trap or the end of the budget, raising the
        frame interrupt whenever a frame of the machine has passed."""
        self.seen = self.cpu.frame_tick
        next_frame = self.frame_ticks
        while self.cpu.pc != EXIT_TRAP and self.elapsed < self.budget:
            self.cpu.ticks_to_stop = min(next_frame, self.budget) - self.elapsed
            self.cpu.run()
            self.elapsed, self.seen = self.now(), self.cpu.frame_tick
            if self.elapsed >= next_frame and self.cpu.pc != EXIT_TRAP:
                self.cpu.on_handle_active_int()
                self.elapsed, self.seen = self.now(), self.cpu.frame_tick
                next_frame += self.frame_ticks

    def so_far(self) -> Run:
        return Run(
            ticks=self.elapsed,
            registers=_registers(self.cpu),
            memory=bytes(self.cpu.memory),
            port_writes=tuple(self.port_writes),
            page=self.paging.page,
            pages=self.paging.contents(),
        )


def _started(
    image: bytes,
    org: int,
    entry: int | None,
    stack_top: int | None,
    budget: int,
    port_input: PortInput,
    machine: Machine,
    banks: Mapping[int, bytes] | None,
) -> _Started:
    cpu = _machine_with_image(image, org)
    paging = _Paging(cpu, machine, banks or {})
    if stack_top is None:
        stack_top = WINDOW if machine.is_paged else DEFAULT_STACK_TOP
    _call_from_exit_trap(cpu, org if entry is None else entry, stack_top)
    started = _Started(cpu, paging, budget, machine.frame_ticks)
    _record_port_writes(started)
    cpu.set_input_callback(port_input)
    cpu.set_get_int_vector_callback(lambda: FLOATING_BUS)
    return started


class _Paging:
    """What each RAM page holds, and the swap of the window's contents when a
    paging port is written."""

    def __init__(self, cpu: Z80Machine, machine: Machine, banks: Mapping[int, bytes]) -> None:
        self._cpu = cpu
        self._machine = machine
        self.page = PAGE_AT_START
        self._pages = {page: bytearray(PAGE_SIZE) for page in range(machine.pages)}
        for page, content in banks.items():
            if page in self._pages:
                self._pages[page][: len(content)] = content
        if machine.is_paged:
            cpu.set_memory_block(WINDOW, bytes(self._pages[self.page]))

    def written(self, port: int, value: int) -> None:
        page = self._machine.page_after(self.page, port, value)
        if page != self.page:
            self._keep_window()
            self._cpu.set_memory_block(WINDOW, bytes(self._pages[page]))
            self.page = page

    def location(self, address: int) -> int:
        in_window = self._machine.is_paged and address >= WINDOW
        return location(self.page if in_window else None, address)

    def contents(self) -> dict[int, bytes]:
        if self._machine.is_paged:
            self._keep_window()
        return {page: bytes(content) for page, content in self._pages.items()}

    def _keep_window(self) -> None:
        self._pages[self.page][:] = self._cpu.memory[WINDOW:MEMORY_SIZE]


def kernel_ticks(with_kernel: Run, without_kernel: Run) -> int:
    return with_kernel.ticks - without_kernel.ticks


def _machine_with_image(image: bytes, org: int) -> Z80Machine:
    if not 0 <= org <= MEMORY_SIZE - len(image):
        raise ValueError(
            f"image of {len(image)} bytes at {org:#06x} does not fit in memory"
        )
    machine = Z80Machine()
    machine.set_memory_block(org, image)
    return machine


def _call_from_exit_trap(machine: Z80Machine, entry: int, stack_top: int) -> None:
    return_slot = (stack_top - 2) % MEMORY_SIZE
    machine.set_memory_block(return_slot, EXIT_TRAP.to_bytes(2, "little"))
    machine.sp = return_slot
    machine.pc = entry
    machine.set_breakpoint(EXIT_TRAP)


def _record_port_writes(started: _Started) -> None:
    """Notes the writes as they happen, each with the T-state it happens at."""

    def written(port: int, value: int) -> None:
        started.port_writes.append(PortWrite(port, value, started.now()))
        started.paging.written(port, value)

    started.cpu.set_output_callback(written)


def _registers(machine: Z80Machine) -> Registers:
    return Registers(
        **{field.name: getattr(machine, field.name) for field in fields(Registers)}
    )


class Ran(dict[int, int]):
    """How often the instruction at each location ran. `ticks` has the
    T-states spent at each, which the count alone does not give: a jump on
    a condition can take one time when it jumps and another when it does
    not."""

    def __init__(self) -> None:
        super().__init__()
        self.ticks: dict[int, int] = {}

    def note(self, location: int, ticks: int) -> None:
        self[location] = self.get(location, 0) + 1
        self.ticks[location] = self.ticks.get(location, 0) + ticks


def executed(
    image: bytes,
    org: int,
    *,
    stack_top: int | None = None,
    most_instructions: int = DEFAULT_INSTRUCTION_BUDGET,
    machine: Machine = SPECTRUM_48K,
    banks: Mapping[int, bytes] | None = None,
) -> Ran:
    """How often the instruction at each location ran before the program
    returned, and what it took, stepping one instruction at a time."""
    cpu = _machine_with_image(image, org)
    paging = _Paging(cpu, machine, banks or {})
    if stack_top is None:
        stack_top = WINDOW if machine.is_paged else DEFAULT_STACK_TOP
    _call_from_exit_trap(cpu, org, stack_top)
    cpu.set_output_callback(paging.written)
    ran, steps = Ran(), 0
    while cpu.pc != EXIT_TRAP:
        if steps == most_instructions:
            raise TickBudgetExceeded(
                f"program did not return within {most_instructions} instructions"
            )
        location, before = paging.location(cpu.pc), cpu.frame_tick
        cpu.ticks_to_stop = 1
        cpu.run()
        ran.note(location, (cpu.frame_tick - before) % EMULATOR_FRAME)
        steps += 1
    return ran
