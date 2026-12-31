"""Puts ``jyt-core`` into the wheel if ``scripts/build_core.sh`` has built it.

Such a wheel is only for the kind of system that builds it. Without the program, the wheel is pure
Python and runs everywhere, so building the package never needs Blood.
"""

from __future__ import annotations

import platform
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

CORE = "binaries/jyt-core"

# Blood builds for macOS 15 and newer
PLATFORMS = {
    ("Linux", "x86_64"): "manylinux_2_17_x86_64.musllinux_1_2_x86_64",
    ("Linux", "aarch64"): "manylinux_2_17_aarch64.musllinux_1_2_aarch64",
    ("Darwin", "arm64"): "macosx_15_0_arm64",
}


class CoreHook(BuildHookInterface):
    """Adds the program and names the systems that can run it."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Change what the wheel holds, and its tag."""
        program = Path(self.root, "packages/mcp_json_yaml_toml", CORE)
        if version == "editable" or not program.is_file():
            return
        system = PLATFORMS[platform.system(), platform.machine()]
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{system}"
        build_data["force_include"][str(program)] = f"mcp_json_yaml_toml/{CORE}"
