from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, fields

from z80 import Z80Machine

MEMORY_SIZE = 0x10000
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
    ticks: int
    registers: Registers
    memory: bytes
    port_writes: tuple[PortWrite, ...]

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
    stack_top: int = DEFAULT_STACK_TOP,
    tick_budget: int = DEFAULT_TICK_BUDGET,
    port_input: PortInput = floating_bus,
) -> Run:
    machine = _machine_with_image(image, org)
    _call_from_exit_trap(machine, org if entry is None else entry, stack_top)
    port_writes = _recorded_port_writes(machine)
    machine.set_input_callback(port_input)
    ticks = _run_to_exit_trap(machine, tick_budget)
    return Run(
        ticks=ticks,
        registers=_registers(machine),
        memory=bytes(machine.memory),
        port_writes=tuple(port_writes),
    )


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


def _recorded_port_writes(machine: Z80Machine) -> list[PortWrite]:
    writes: list[PortWrite] = []
    machine.set_output_callback(
        lambda port, value: writes.append(PortWrite(port, value))
    )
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
    stack_top: int = DEFAULT_STACK_TOP,
    most_instructions: int = DEFAULT_INSTRUCTION_BUDGET,
) -> dict[int, int]:
    """How often the instruction at each address ran before the program
    returned, stepping one instruction at a time."""
    machine = _machine_with_image(image, org)
    _call_from_exit_trap(machine, org, stack_top)
    counts: Counter[int] = Counter()
    while machine.pc != EXIT_TRAP:
        if counts.total() == most_instructions:
            raise TickBudgetExceeded(
                f"program did not return within {most_instructions} instructions"
            )
        counts[machine.pc] += 1
        machine.ticks_to_stop = 1
        machine.run()
    return dict(counts)
