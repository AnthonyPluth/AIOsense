#!/usr/bin/env python3
"""List the Home Assistant entities an ESPHome config exposes.

Four devices pull these packages by path, so a package edit that renames,
removes or re-classes an entity reaches them without anyone noticing. This
script turns a config into a stable, sorted entity list that CI compares
against a committed snapshot.

It runs ``esphome config <config>`` (from the config's directory), parses the
validated YAML it prints, and emits one line per exposed entity:

    domain.platform | name | device_class=... | unit=... | state_class=... | category=... | disabled=false

A ``key=`` field is left out when the config does not set it; ``disabled`` is
always printed. Entities without a name, or marked ``internal: true``, are
skipped. Sub-entities nested in a platform item (``bme68x_bsec2: temperature:``,
``ld2450: target_1: x:``) are attributed to the item's domain and platform.

Usage (from esphome/tests/, or with any path to a config):

    python tools/entities.py c3-bsec2.yaml                                # print the list
    python tools/entities.py c3-bsec2.yaml --check entities/c3-bsec2.txt  # exit 1 + diff if it changed
    python tools/entities.py c3-bsec2.yaml --write entities/c3-bsec2.txt  # (re)generate the snapshot

Needs only the standard library and PyYAML (installed with ESPHome).
"""

from __future__ import annotations

import argparse
import difflib
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ENTITY_DOMAINS = frozenset(
    {
        "sensor",
        "binary_sensor",
        "text_sensor",
        "switch",
        "button",
        "number",
        "select",
        "text",
        "light",
        "fan",
        "cover",
        "climate",
        "lock",
        "valve",
        "event",
        "update",
        "datetime",
        "media_player",
        "alarm_control_panel",
    }
)

# (field label, config key), in output order.
FIELDS = (
    ("device_class", "device_class"),
    ("unit", "unit_of_measurement"),
    ("state_class", "state_class"),
    ("category", "entity_category"),
)

# How deep to look for sub-entities inside a platform item. ld2450 needs two
# levels (target_1: x: name: ...); a cap keeps the walk from wandering.
MAX_NESTING = 3


class _Loader(yaml.SafeLoader):
    """SafeLoader that reads ESPHome's custom tags (!lambda, !secret, ...) as plain values."""


def _plain(loader: yaml.SafeLoader, _suffix: str, node: yaml.Node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


_Loader.add_multi_constructor("!", _plain)


def find_esphome() -> str:
    """Prefer the esphome next to this Python (same venv), else PATH."""
    bindir = Path(sys.executable).parent
    for name in ("esphome", "esphome.exe"):
        candidate = bindir / name
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("esphome")
    if found:
        return found
    sys.exit("entities.py: esphome not found next to this Python or on PATH")


def load_config(config: Path) -> dict:
    proc = subprocess.run(
        [find_esphome(), "config", config.name],
        cwd=config.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        sys.stderr.write(proc.stdout)
        sys.exit(proc.returncode)
    data = yaml.load(proc.stdout, Loader=_Loader)
    if not isinstance(data, dict):
        sys.exit(f"entities.py: unexpected output from esphome config {config}")
    return data


def _is_entity(item: dict) -> bool:
    name = item.get("name")
    return isinstance(name, str) and name.strip() != "" and item.get("internal") is not True


def _line(domain: str, platform: str, item: dict) -> str:
    parts = [f"{domain}.{platform}", item["name"]]
    for label, key in FIELDS:
        if key in item and item[key] is not None:
            parts.append(f"{label}={item[key]}")
    disabled = item.get("disabled_by_default") is True
    parts.append(f"disabled={'true' if disabled else 'false'}")
    return " | ".join(parts)


def _walk(domain: str, platform: str, mapping: dict, depth: int, out: list[str]) -> None:
    """Collect named sub-entity mappings below a platform item (mappings only, not lists)."""
    if depth > MAX_NESTING:
        return
    for value in mapping.values():
        if not isinstance(value, dict):
            continue
        if "name" in value:
            if _is_entity(value):
                out.append(_line(domain, platform, value))
        else:
            _walk(domain, platform, value, depth + 1, out)


def entities(config: dict) -> list[str]:
    out: list[str] = []
    for domain, items in config.items():
        if domain not in ENTITY_DOMAINS or not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or "platform" not in item:
                continue
            platform = str(item["platform"])
            if "name" in item:
                if _is_entity(item):
                    out.append(_line(domain, platform, item))
            else:
                _walk(domain, platform, item, 1, out)
    return sorted(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("config", type=Path, help="ESPHome config, e.g. esphome/tests/c3-bsec2.yaml")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", type=Path, metavar="SNAPSHOT", help="exit 1 with a diff if SNAPSHOT differs")
    group.add_argument("--write", type=Path, metavar="SNAPSHOT", help="write the list to SNAPSHOT")
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8")
    text = "".join(line + "\n" for line in entities(load_config(args.config.resolve())))

    if args.write:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(text, encoding="utf-8", newline="\n")
        return 0
    if args.check:
        expected = args.check.read_text(encoding="utf-8") if args.check.exists() else ""
        if expected == text:
            return 0
        sys.stdout.writelines(
            difflib.unified_diff(
                expected.splitlines(keepends=True),
                text.splitlines(keepends=True),
                fromfile=f"{args.check} (snapshot)",
                tofile=f"{args.config} (current)",
            )
        )
        return 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
