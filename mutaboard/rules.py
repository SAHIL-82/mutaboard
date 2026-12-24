"""The four chip rules, checked on the register accesses that Renode recorded.

  R1  Error    a peripheral is used before its clock is enabled
  R2  Warning  a read-modify-write clears interrupt flags that the code did not mean to clear
  R3  Warning  a reserved bit is changed from its reset value
  R4  Error    a read-only register is written

R1, R3 and R4 need only the recording and the register facts from `svd.py`. R2 also needs
the instructions between the read and the write, because the same values can come from
correct code. Every step is plain arithmetic, so the same recording always gives the same
findings. Findings stand beside the verdicts and never change the two scores.
"""

import re
from collections import namedtuple

from mutaboard.svd import ALL_BITS, bit_text

LEVELS = {"R1": "Error", "R2": "Warning", "R3": "Warning", "R4": "Error"}

# ---- What Renode wrote down ----

Access = namedtuple("Access", "at_ms pc address size value is_write")
RESTART = "restart"  # the chip was reset, so every clock is off again

SIZES = {
    "Byte": 1, "Word": 2, "DoubleWord": 4,  # the bus calls 32 bits a double word
    "UInt16": 2, "UInt32": 4,  # a peripheral calls them UInt32
}
_TIME = r"^\[(?P<h>\d+):(?P<m>\d\d):(?P<s>\d\d\.\d+)\]\s+\[\w+\] "
_NUMBER = r"0x[0-9A-Fa-f]+"
# usart2: [cpu: 0x800009A] WriteUInt32 to 0xC (Control1), value 0x2000
_SIMULATED = re.compile(
    _TIME + rf"(?P<source>[\w.]+): \[cpu: (?P<pc>{_NUMBER})\] (?P<kind>Read|Write)(?P<size>\w+) "
    rf"(?:from|to) (?P<offset>{_NUMBER})[^,]*, (?:returned|value) (?P<value>{_NUMBER})",
)
# Renode has no SYSCFG and no ADC, for example. It logs those accesses in other words.
_NOT_SIMULATED = re.compile(
    _TIME + rf"sysbus: \[cpu: (?P<pc>{_NUMBER})\] .*?(?P<kind>Read|Write)(?P<size>Byte|Word|DoubleWord)"
    rf".*?(?:\((?P<named>{_NUMBER})\)|peripheral at (?P<bare>{_NUMBER}))",
)
_VALUE = re.compile(rf"(?:value|SVD:|returning) (?P<value>{_NUMBER})")
_RESTART = re.compile(r"cpu: Setting initial values: ")

_ADDRESS = re.compile(r"<(0x[0-9A-Fa-f]+), 0x[0-9A-Fa-f]+>")
_PERIPHERAL = re.compile(r"[├└]── (\w+) \(")


def read_addresses(console):
    """Where each peripheral starts, from the output of Renode's `peripherals` command."""
    addresses, name = {}, None
    for line in console.splitlines():
        if found := _PERIPHERAL.search(line):
            name = found.group(1)
        elif name and (found := _ADDRESS.search(line)):
            addresses.setdefault(name, int(found.group(1), 16))
    return addresses


def read_accesses(text, addresses):
    """Every register access of the firmware, in order, and RESTART for a chip reset."""
    for line in text.splitlines():
        if "[cpu: " not in line:
            if _RESTART.search(line):
                yield RESTART
            continue
        if found := _SIMULATED.match(line):
            if found["source"] not in addresses:
                continue
            address = addresses[found["source"]] + int(found["offset"], 16)
            value = int(found["value"], 16)
        elif found := _NOT_SIMULATED.match(line):
            address = int(found["named"] or found["bare"], 16)
            # The value is before the address or after it, depending on the message. A read from
            # an address that nobody knows has no value.
            value = _VALUE.search(line[found.start("size"):])
            value = int(value["value"], 16) if value else 0
        else:
            continue
        if found["size"] not in SIZES:
            continue
        at_ms = (int(found["h"]) * 3600 + int(found["m"]) * 60 + float(found["s"])) * 1000
        yield Access(
            at_ms, int(found["pc"], 16), address, SIZES[found["size"]], value,
            found["kind"] == "Write",
        )


# ---- The rules ----


class RuleCheck:
    """Collects the findings of every run. One problem is one finding, however often it is seen."""

    MAX_GAP = 128  # bytes of code between the read and the write of one C statement

    def __init__(self, chip):
        self.chip = chip
        self.found = {}  # what makes a finding unique -> the finding
        self.suspects = {}  # (register address, read pc, write pc) -> what was seen there

    def add(self, run, trace, accesses):
        """Check one recording."""
        switches = {clock.address: self.chip.register_at(clock.address).reset_value
                    for clock in self.chip.clocks.values()}
        clocks, last_read = dict(switches), {}
        for access in accesses:
            if access == RESTART:
                clocks, last_read = dict(switches), {}
                continue
            register = self.chip.register_at(access.address)
            if register is None:
                continue
            seen = (run, trace, access)

            clock = self.chip.clocks.get(register.peripheral)
            if clock and not clocks[clock.address] >> clock.bit & 1:
                self._report(
                    "R1", register.peripheral, register, seen,
                    f"{register.peripheral} is used while its clock is off: "
                    f"bit {clock.bit} of RCC_{clock.register} is 0",
                )

            if register.peripheral in self.chip.not_compared:
                continue  # a mistake in the SVD file would look like a mistake in the firmware

            # A byte or half-word access touches only part of the register.
            shift = 8 * (access.address & 3)
            touched = ((1 << 8 * access.size) - 1) << shift & ALL_BITS
            value = access.value << shift & touched
            if not access.is_write:
                last_read[register.address] = (value, touched, access.pc)
                continue
            if register.address in clocks:
                clocks[register.address] = clocks[register.address] & ~touched | value

            if register.access == "read-only":
                self._report(
                    "R4", (register.address, access.pc), register, seen,
                    f"{register.peripheral}_{register.name} is read-only, but the firmware writes "
                    f"{access.value:#x} to it",
                )
                continue
            before, was_read, read_pc = last_read.get(register.address, (0, 0, None))
            changed = (value ^ register.reset_value) & register.reserved & touched
            # Writing back what was just read is not the firmware's doing. The simulator may
            # return another value for a reserved bit than the real chip.
            changed &= ~(was_read & ~(value ^ before))
            if changed:
                self._report(
                    "R3", (register.address, access.pc), register, seen,
                    f"writing {access.value:#x} changes reserved bits {bit_text(changed)} of "
                    f"{register.peripheral}_{register.name}. They must keep their reset value",
                )
            self._suspect(register, value, before, read_pc, seen)

    def _suspect(self, register, value, before, read_pc, seen):
        """Remember a write that cleared flags which had just been read as 1."""
        write_pc = seen[2].pc
        cleared = value & before & register.write_1_to_clear
        if cleared and read_pc is not None and 0 < write_pc - read_pc <= self.MAX_GAP:
            stays = before & ~value & register.write_1_to_clear
            place = (register.address, read_pc, write_pc)
            self.suspects.setdefault(place, []).append((cleared, stays, seen))

    def code_needed(self):
        """The (start, length) of the code that rule R2 has to look at."""
        return sorted({
            (read_pc, write_pc - read_pc + 4) for _, read_pc, write_pc in self.suspects
        })

    def findings(self, code):
        """Every finding, in the order R1 to R4. `code` comes from `read_code`."""
        for (address, read_pc, write_pc), cases in self.suspects.items():
            register = self.chip.register_at(address)
            how = how_value_was_made(code, read_pc, write_pc)
            if not how.is_read_modify_write:
                continue
            for cleared, stays, seen in cases:
                if how.wanted is not None:
                    lost = cleared & ~how.wanted
                else:
                    # The mask is in a CPU register, so its value is not known. With one flag
                    # it may well be the one that was meant. With more, it was all of them.
                    lost = cleared if cleared & (cleared - 1) else 0
                if lost:
                    message = (
                        f"a read-modify-write of {register.peripheral}_{register.name} cleared "
                        f"{_flag_names(register, lost)}. Its flags are cleared by writing 1, and "
                        "this wrote back the 1s that it had read"
                    )
                    if stays:
                        message += f". {_flag_names(register, stays)} stays set"
                    self._report("R2", (address, write_pc), register, seen, message)
        return sorted(self.found.values(), key=lambda finding: finding["rule"])

    def _report(self, rule, unique, register, seen, message):
        run, trace, access = seen
        finding = self.found.setdefault((rule, unique), {
            "rule": rule,
            "level": LEVELS[rule],
            "peripheral": register.peripheral,
            "register": register.name,
            "message": message,
            "runs": [],
            "evidence": {"at_ms": int(access.at_ms), "pc": f"0x{access.pc:08X}", "trace": trace},
        })
        if run not in finding["runs"]:
            finding["runs"].append(run)


def _flag_names(register, mask):
    return ", ".join(register.fields.get(bit, f"bit {bit}") for bit in range(32) if mask >> bit & 1)


# ---- Rule R2: how did the code make the value that it wrote? ----
#
#   EXTI->PR |= F     ldr r3, [r2]   orr r3, r3, #F   str r3, [r2]    a mistake
#   EXTI->PR &= ~F    ldr r3, [r2]   bic r3, r3, #F   str r3, [r2]    a mistake
#   if (EXTI->PR & F) EXTI->PR = F
#                     ldr r3, [r2]   tst r3, #F       movs r3, #F     str r3, [r2]    correct
#
# So follow the loaded value from the read to the write. If it arrives there after an ORR or
# a BIC, the code changed one flag and wrote all the others back.

How = namedtuple("How", "is_read_modify_write wanted")  # wanted: flags the code named, or None
_NOT_ONE = How(False, None)

_INSTRUCTION = re.compile(r"^(0x[0-9a-fA-F]+):\s+[0-9a-fA-F ]+?\s+([a-z][\w.]*)\s*(.*?)\s*$")
_IMMEDIATE = re.compile(r"^#(-?(?:0x[0-9a-fA-F]+|\d+))$")  # not the shift in "r0, lsl #8"
_CONDITIONS = "eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le"
_NAME = re.compile(rf"^(ldr|str|orr|bic|and|bfi|bfc|mov)[bh]?s?(?:{_CONDITIONS})?(?:\.[wn])?$")
# These do not put a new value into their first operand.
_NO_RESULT = re.compile(rf"^(str|stm|cmp|cmn|tst|teq|push|it|cbn?z|nop|b({_CONDITIONS})?(\.[wn])?$)")
_CALL = re.compile(r"^blx?(\.w)?$")


def read_code(text):
    """{address: (name, operands)} from Renode's disassembler."""
    code = {}
    for line in text.splitlines():
        if found := _INSTRUCTION.match(line.strip()):
            operands = [part.strip() for part in found[3].split(",")]
            code[int(found[1], 16)] = (found[2], operands)
    return code


def how_value_was_made(code, read_pc, write_pc):
    """Follow the value from the load at read_pc to the store at write_pc."""
    if read_pc not in code or write_pc not in code:
        return _NOT_ONE
    # For each CPU register that holds the loaded value: was it changed, and which flags did
    # the code add by name?
    holds = {code[read_pc][1][0]: How(False, 0)}
    for address in sorted(a for a in code if read_pc < a < write_pc):
        name, operands = code[address]
        found = _NAME.match(name)
        kind, target = found and found[1], operands[0]
        if kind in ("orr", "bic", "and", "mov", "bfi", "bfc"):
            holds = _step(holds, kind, target, operands)
        elif _CALL.match(name):
            # A called function may change these registers.
            holds = {r: how for r, how in holds.items() if r not in ("r0", "r1", "r2", "r3", "r12")}
        elif name.startswith(("pop", "ldm", "ldrd", "umull", "smull")):
            holds = {r: how for r, how in holds.items() if r not in _registers(operands)}
        elif not _NO_RESULT.match(name):
            holds.pop(target, None)
    return holds.get(code[write_pc][1][0], _NOT_ONE)


def _step(holds, kind, target, operands):
    holds = dict(holds)
    immediate = _IMMEDIATE.match(operands[-1])
    # "orrs r3, r0" is short for "orrs r3, r3, r0". BFI and BFC change their target in place.
    in_place = kind in ("bfi", "bfc") or (len(operands) == 2 and kind != "mov")
    sources = operands if in_place else operands[1:]
    old = next((holds[source] for source in sources if source in holds), None)
    if kind == "bic" and operands[-1] in holds:
        old = None  # the loaded value is the mask here, not the value being changed
    if old is None:
        holds.pop(target, None)
    elif kind in ("mov", "and"):
        # A copy, or a choice of flags as in PR = PR & MASK. Both are on purpose.
        holds[target] = old
    elif kind in ("bic", "bfc"):
        holds[target] = How(True, old.wanted)
    else:
        if kind == "bfi":
            low, width = (int(operand.lstrip("#"), 0) for operand in operands[-2:])
            added = ((1 << width) - 1) << low
        else:
            added = int(immediate[1], 0) & ALL_BITS if immediate else None
        known = added is not None and old.wanted is not None
        holds[target] = How(True, old.wanted | added if known else None)
    return holds


def _registers(operands):
    return {operand.strip("{} ") for operand in operands}
