"""Read the library of hardware changes (`variants/`).

`variants/*.yaml` came first and holds the changes for the HMC5883L. A later sensor has its
own folder, like `variants/bmp280/`, because the same change needs another source there and
the user approves it separately.

The field names are frozen at the end of milestone M2. See CLAUDE.md.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

VARIANTS_DIR = Path(__file__).resolve().parent.parent / "variants"

# What each kind of reference part is. The names are switches of the sensor model.
# "genuine" follows the datasheet. "clone" is a compatible part with no output lock.
REFERENCE_PARTS = {
    "hmc5883l": {
        "genuine": {"output_lock": True},
        "clone": {"output_lock": False},
    },
    "bmp280": {
        "genuine": {"maximum_measurement_time": False},
    },
}

FIELDS = ["id", "title", "applies_to", "set", "requires", "source", "status", "approved_by"]
REQUIRES = {"correct_value", "safe_failure", "either"}
SOURCE_KINDS = {"datasheet", "erratum", "paper", "documentation"}
GROUPS = "VFDP"  # the order of the groups in the library


class VariantError(Exception):
    """A variant file cannot be used."""


@dataclass(frozen=True)
class Variant:
    id: str
    title: str
    applies_to: list
    settings: dict  # the "set" field
    requires: str
    source: dict
    status: str
    approved_by: str | None

    @property
    def is_approved(self):
        return self.status == "approved"

    @property
    def is_timed(self):
        """True for a fault that starts during the run, not before it."""
        return any(name.endswith("_at_ms") for name in self.settings)

    def as_dict(self):
        """The variant with the field names of its file."""
        return {
            "id": self.id, "title": self.title, "applies_to": self.applies_to,
            "set": self.settings, "requires": self.requires, "source": self.source,
            "status": self.status, "approved_by": self.approved_by,
        }


def load_variant(path):
    """Read one variant file and check it. Raises VariantError."""
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise VariantError(f"cannot read {path}: {error}") from error

    def require(condition, text):
        if not condition:
            raise VariantError(f"{path}: {text}")

    require(isinstance(data, dict), "must hold the fields " + ", ".join(FIELDS))
    unknown, missing = set(data) - set(FIELDS), set(FIELDS) - set(data)
    require(not unknown, f"unknown field: {', '.join(map(str, unknown))}")
    require(not missing, f"missing field: {', '.join(missing)}")
    require(re.fullmatch(rf"[{GROUPS}]\d+", str(data["id"])), "id must look like V3")
    require(data["id"] == path.stem, "id must match the file name")
    require(isinstance(data["title"], str) and data["title"].strip(), "title is empty")
    require(isinstance(data["applies_to"], list) and data["applies_to"], "applies_to is empty")
    require(isinstance(data["set"], dict) and data["set"], "set is empty")
    require(data["requires"] in REQUIRES, f"requires must be one of {sorted(REQUIRES)}")

    source = data["source"]
    require(
        isinstance(source, dict) and set(source) == {"kind", "url", "page"},
        "source must have kind, url and page",
    )
    require(source["kind"] in SOURCE_KINDS, f"source kind must be one of {sorted(SOURCE_KINDS)}")
    require(re.fullmatch(r"https?://\S+", str(source["url"])), "source url must be a web address")
    require(data["status"] in {"draft", "approved"}, "status must be draft or approved")
    if data["status"] == "approved":
        require(data["approved_by"], "approved_by must name the person who approved it")
    else:
        require(data["approved_by"] is None, "approved_by must be null while status is draft")

    return Variant(
        id=data["id"], title=data["title"], applies_to=data["applies_to"], settings=data["set"],
        requires=data["requires"], source=source, status=data["status"],
        approved_by=data["approved_by"],
    )


def load_variants(sensor, folder=VARIANTS_DIR):
    """Every variant that applies to this sensor, in the order V, F, D, P."""
    if sensor not in REFERENCE_PARTS:
        raise VariantError(f"unknown sensor {sensor}. Known: {', '.join(sorted(REFERENCE_PARTS))}")
    paths = [*Path(folder).glob("*.yaml"), *(Path(folder) / sensor).glob("*.yaml")]
    if not paths:
        raise VariantError(f"there are no variant files in {folder}")
    variants = {}
    for path in paths:
        variant = load_variant(path)
        if sensor in variant.applies_to:
            if variant.id in variants:
                raise VariantError(f"{path}: there is already a {variant.id} for the {sensor}")
            variants[variant.id] = variant
    return sorted(variants.values(), key=lambda v: (GROUPS.index(v.id[0]), int(v.id[1:])))


def part_settings(sensor, reference_part, variant=None):
    """The switches of the sensor model for the reference part, or for one variant of it."""
    settings = dict(REFERENCE_PARTS[sensor][reference_part])
    if variant is None:
        return settings
    changes = dict(variant.settings)
    if "output_lock" in changes:
        # V1 means "the lock differs from the reference part", so it is always the opposite.
        changes["output_lock"] = not settings["output_lock"]
    return {**settings, **changes}
