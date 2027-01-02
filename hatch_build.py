"""Puts ``jyt-core`` into the wheel if ``scripts/build_core.sh`` has built it.

Such a wheel is only for the kind of system that the program is for. Without the program, the wheel
is pure Python and runs everywhere, so building the package never needs Blood.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

BINARIES = "mcp_json_yaml_toml/binaries"

# How a program starts, by the system that runs it. Blood builds for macOS 15 and newer
STARTS = {
    b"\x7fELF\x02\x01": {
        b"\x3e\x00": "manylinux_2_17_x86_64.musllinux_1_2_x86_64",
        b"\xb7\x00": "manylinux_2_17_aarch64.musllinux_1_2_aarch64",
    },
    b"\xcf\xfa\xed\xfe": {
        b"\x07\x00\x00\x01": "macosx_15_0_x86_64",
        b"\x0c\x00\x00\x01": "macosx_15_0_arm64",
    },
}


def find_platform(program: Path) -> str:
    """Read from a program which systems run it, because a Mac also builds for the other kind."""
    start = program.read_bytes()[:4096]
    if start[:2] == b"MZ":
        header = int.from_bytes(start[0x3C:0x40], "little")
        if start[header : header + 6] == b"PE\0\0\x64\x86":
            return "win_amd64"
    elif start[:6] in STARTS:
        return STARTS[start[:6]][start[18:20]]
    elif start[:4] in STARTS:
        return STARTS[start[:4]][start[4:8]]
    msg = f"No wheel tag is known for the system of {program}"
    raise ValueError(msg)


class CoreHook(BuildHookInterface):
    """Adds the program and names the systems that can run it."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Change what the wheel holds, and its tag."""
        programs = list(Path(self.root, "packages", BINARIES).glob("jyt-core*"))
        if version == "editable" or not programs:
            return
        [program] = programs
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{find_platform(program)}"
        build_data["force_include"][str(program)] = f"{BINARIES}/{program.name}"
