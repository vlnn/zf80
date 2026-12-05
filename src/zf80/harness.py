from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields

from z80 import Z80Machine

from zf80.instructions import WINDOW, location
from zf80.machines import PAGE_AT_START, SPECTRUM_48K, Machine

MEMORY_SIZE = 0x10000
PAGE_SIZE = MEMORY_SIZE - WINDOW
EXIT_TRAP = 0x0000
DEFAULT_STACK_TOP = MEMORY_SIZE
DEFAULT_TICK_BUDGET = 100_000_000
DEFAULT_INSTRUCTION_BUDGET = 2_000_000
FLOATING_BUS = 0xFF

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
    port: int
    value: int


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
) -> Run:
    """Runs an image until it returns. On a machine with paging the stack
    starts below the window, since what is in the window comes and goes."""
    cpu = _machine_with_image(image, org)
    paging = _Paging(cpu, machine, banks or {})
    if stack_top is None:
        stack_top = WINDOW if machine.is_paged else DEFAULT_STACK_TOP
    _call_from_exit_trap(cpu, org if entry is None else entry, stack_top)
    port_writes = _recorded_port_writes(cpu, paging)
    cpu.set_input_callback(port_input)
    ticks = _run_to_exit_trap(cpu, tick_budget)
    return Run(
        ticks=ticks,
        registers=_registers(cpu),
        memory=bytes(cpu.memory),
        port_writes=tuple(port_writes),
        page=paging.page,
        pages=paging.contents(),
    )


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


def _recorded_port_writes(machine: Z80Machine, paging: _Paging) -> list[PortWrite]:
    writes: list[PortWrite] = []

    def written(port: int, value: int) -> None:
        writes.append(PortWrite(port, value))
        paging.written(port, value)

    machine.set_output_callback(written)
    return writes


def _run_to_exit_trap(machine: Z80Machine, tick_budget: int) -> int:
    machine.ticks_to_stop = tick_budget
    while machine.pc != EXIT_TRAP and machine.ticks_to_stop:
        machine.run()
    # The emulator clamps an overshot budget to zero, so a count is exact
    # only while ticks remain.
    if not machine.ticks_to_stop:
        raise TickBudgetExceeded(
            f"program did not reach the exit trap within {tick_budget} T-states"
        )
    return tick_budget - machine.ticks_to_stop


def _registers(machine: Z80Machine) -> Registers:
    return Registers(
        **{field.name: getattr(machine, field.name) for field in fields(Registers)}
    )


def executed(
    image: bytes,
    org: int,
    *,
    stack_top: int | None = None,
    most_instructions: int = DEFAULT_INSTRUCTION_BUDGET,
    machine: Machine = SPECTRUM_48K,
    banks: Mapping[int, bytes] | None = None,
) -> dict[int, int]:
    """How often the instruction at each location ran before the program
    returned, stepping one instruction at a time."""
    cpu = _machine_with_image(image, org)
    paging = _Paging(cpu, machine, banks or {})
    if stack_top is None:
        stack_top = WINDOW if machine.is_paged else DEFAULT_STACK_TOP
    _call_from_exit_trap(cpu, org, stack_top)
    cpu.set_output_callback(paging.written)
    counts: Counter[int] = Counter()
    while cpu.pc != EXIT_TRAP:
        if counts.total() == most_instructions:
            raise TickBudgetExceeded(
                f"program did not return within {most_instructions} instructions"
            )
        counts[paging.location(cpu.pc)] += 1
        cpu.ticks_to_stop = 1
        cpu.run()
    return dict(counts)
