"""What the chip's registers mean: ST's SVD file plus our corrections.

An SVD file is an XML list of every register of a chip: its address, its fields, its
value after a reset, and whether software may write it. ST's file has mistakes and
gaps, so `datasheets/stm32f4_svd_overrides.yaml` corrects them. Every correction there
names the page of the reference manual that proves it.
"""

import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

DATASHEETS = Path(__file__).resolve().parent.parent / "datasheets"
SVD_FILE = DATASHEETS / "STM32F407.svd"
OVERRIDES_FILE = DATASHEETS / "stm32f4_svd_overrides.yaml"

ALL_BITS = 0xFFFFFFFF
ACCESS = {"read-only", "write-only", "read-write"}
CLOCK_REGISTER = re.compile(r"A[HP]B\dENR")  # not AHB1LPENR, which is for sleep mode


class SvdError(Exception):
    """The SVD file or the override file cannot be used."""


@dataclass(frozen=True)
class Register:
    peripheral: str
    name: str
    address: int
    access: str
    reset_value: int
    reserved: int  # a 1 for every bit that must keep its reset value
    write_1_to_clear: int = 0  # a 1 for every flag that is cleared by writing 1 to it
    fields: dict = field(default_factory=dict)  # bit number -> field name


@dataclass(frozen=True)
class Clock:
    """The switch in the RCC that turns a peripheral on."""

    register: str
    bit: int
    address: int


@dataclass
class Chip:
    registers: dict  # address -> Register
    clocks: dict  # peripheral name -> Clock
    not_compared: set = field(default_factory=set)  # peripherals whose facts nobody has checked

    def register_at(self, address):
        """The register that holds this byte, or None. Every register is 4 bytes wide."""
        return self.registers.get(address & ~3)


def load_chip(svd_file=SVD_FILE, overrides_file=OVERRIDES_FILE):
    """Read the SVD file and correct it. Pass overrides_file=None for the raw file."""
    try:
        root = ElementTree.parse(svd_file).getroot()
    except (OSError, ElementTree.ParseError) as error:
        raise SvdError(f"cannot read {svd_file}: {error}") from error
    registers = _read_registers(root)
    chip = Chip(registers, _find_clocks(registers))
    if overrides_file is not None:
        _apply_overrides(chip, Path(overrides_file))
    return chip


# ---- The SVD file ----


def _number(text):
    text = text.strip().lower()
    # One reset value in ST's file is written "00000010", which is hexadecimal too.
    return int(text, 16) if text.startswith(("0x", "00")) else int(text)


def _read_registers(root):
    peripherals = {p.findtext("name"): p for p in root.iter("peripheral")}
    found = {}
    for name, peripheral in peripherals.items():
        base = _number(peripheral.findtext("baseAddress"))
        # GPIOC, for example, only says "the same registers as GPIOI".
        source = peripheral
        while source.find("registers") is None:
            source = peripherals[source.get("derivedFrom")]
        for element in source.find("registers").iter("register"):
            register = _read_register(name, base, element)
            other = found.get(register.address)
            found[register.address] = _merge(other, register) if other else register
    return found


def _read_register(peripheral, base, element):
    fields, used, kinds = {}, 0, set()
    for item in element.iter("field"):
        offset, width = _number(item.findtext("bitOffset")), _number(item.findtext("bitWidth"))
        used |= ((1 << width) - 1) << offset
        fields.update(dict.fromkeys(range(offset, offset + width), item.findtext("name")))
        kinds.add(item.findtext("access"))
    # Some registers only give the access of each field.
    only = kinds.pop() if len(kinds) == 1 else None
    access = element.findtext("access") or only or "read-write"
    return Register(
        peripheral=peripheral,
        name=element.findtext("name"),
        address=base + _number(element.findtext("addressOffset")),
        access=access if access in ACCESS else "read-write",
        reset_value=_number(element.findtext("resetValue") or "0"),
        reserved=~used & ALL_BITS if used else 0,
        fields=fields,
    )


def _merge(first, second):
    """Two views of one address, like TIM2_CCMR1 for input and for output."""
    return replace(
        first,
        access=first.access if first.access == second.access else "read-write",
        reserved=first.reserved & second.reserved,
        fields={**second.fields, **first.fields},
    )


def _find_clocks(registers):
    """The bit I2C1EN in RCC_APB1ENR is the clock switch of I2C1, and so on."""
    peripherals = {register.peripheral for register in registers.values()}
    clocks = {}
    for register in registers.values():
        if register.peripheral == "RCC" and CLOCK_REGISTER.fullmatch(register.name):
            for bit, name in register.fields.items():
                if name.removesuffix("EN") in peripherals:
                    clocks[name.removesuffix("EN")] = Clock(register.name, bit, register.address)
    return clocks


# ---- The corrections ----


def bits(text):
    """Turn the text 19:16, 3 into a number with a 1 in the bits 19, 18, 17, 16 and 3."""
    mask = 0
    for part in str(text).split(","):
        high, _, low = part.strip().partition(":")
        for bit in range(int(low or high), int(high) + 1):
            mask |= 1 << bit
    return mask


def bit_text(mask):
    """The opposite of `bits`, for messages."""
    parts, bit = [], 31
    while bit >= 0:
        if mask >> bit & 1:
            high = bit
            while bit > 0 and mask >> (bit - 1) & 1:
                bit -= 1
            parts.append(f"{high}:{bit}" if high != bit else f"{bit}")
        bit -= 1
    return ", ".join(parts)


NOTES = {"page", "reason"}  # what every correction has to have
CLOCK_FIELDS = NOTES | {"peripherals", "register", "bit"}
CORRECTIONS = {"access", "reset_value", "reserved", "not_reserved", "write_1_to_clear"}


def _apply_overrides(chip, path):
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        clocks, corrections = data["clock_enables"], data["registers"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as error:
        raise SvdError(f"cannot read {path}: {error!r}") from error
    by_name = {f"{r.peripheral}.{r.name}": r for r in chip.registers.values()}
    chip.not_compared = set(data.get("not_compared", []))
    if unknown := chip.not_compared - {r.peripheral for r in chip.registers.values()}:
        raise SvdError(f"{path}: the SVD file has no peripheral {', '.join(sorted(unknown))}")

    def find(name):
        if name not in by_name:
            raise SvdError(f"{path}: the SVD file has no register {name}")
        return by_name[name]

    for entry in clocks:
        _check_entry(path, entry, CLOCK_FIELDS, CLOCK_FIELDS)
        switch = find(f"RCC.{entry['register']}")
        for peripheral in entry["peripherals"]:
            chip.clocks[peripheral] = Clock(switch.name, entry["bit"], switch.address)

    for entry in corrections:
        _check_entry(path, entry, NOTES | {"registers"}, NOTES | {"registers"} | CORRECTIONS)
        for name in entry["registers"]:
            old = find(name)
            reserved = old.reserved | bits(entry["reserved"]) if "reserved" in entry else old.reserved
            if "not_reserved" in entry:
                reserved &= ~bits(entry["not_reserved"])
            new = replace(
                old,
                access=entry.get("access", old.access),
                reset_value=entry.get("reset_value", old.reset_value),
                reserved=reserved,
                write_1_to_clear=(
                    bits(entry["write_1_to_clear"])
                    if "write_1_to_clear" in entry else old.write_1_to_clear
                ),
            )
            by_name[name] = chip.registers[old.address] = new


def _check_entry(path, entry, required, allowed):
    unknown, missing = set(entry) - allowed, required - set(entry)
    if unknown or missing:
        problems = [f"unknown field {name}" for name in sorted(unknown)]
        problems += [f"missing field {name}" for name in sorted(missing)]
        raise SvdError(f"{path}: {', '.join(problems)} in {entry}")
    if not isinstance(entry["page"], int) or not str(entry["reason"]).strip():
        raise SvdError(f"{path}: page must be a page number, and reason must not be empty: {entry}")
    if entry.get("access", "read-write") not in ACCESS:
        raise SvdError(f"{path}: access must be one of {sorted(ACCESS)}")
