"""The operating system of this computer, for code that does not ask which one it is."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Protocol

if sys.platform == "win32":
    from mcp_json_yaml_toml.systems import windows as this_system
elif sys.platform == "darwin":
    from mcp_json_yaml_toml.systems import macos as this_system
else:
    from mcp_json_yaml_toml.systems import linux as this_system

if TYPE_CHECKING:
    from mcp_json_yaml_toml.openssl import Way


class System(Protocol):
    """What the file of each operating system has."""

    def certificate_ways(self) -> tuple[Way, ...]:
        """Give the ways to check a certificate, in the order to try them."""


system: System = this_system
