"""Running ``jyt-core``, the program in Blood that comes with the package.

Only the packages for some systems have it. The others do the same work in Python.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from mcp_json_yaml_toml.json_utils import dump_json

__all__ = ["CORE_PATH", "run_core"]

logger = logging.getLogger(__name__)

CORE_NAME = "jyt-core.exe" if os.name == "nt" else "jyt-core"

CORE_PATH = Path(__file__).parent.parent / "binaries" / CORE_NAME

CORE_SECONDS = 30


def run_core(command: str, data: Any) -> dict[str, Any] | None:
    """Give JSON data to a command of the program, and read its answer.

    Returns:
        The answer, or None if this package has no such program or it failed.

    Raises:
        ValueError: If JSON cannot hold the data.
    """
    if not CORE_PATH.is_file():
        return None
    text = dump_json(data)
    try:
        result = subprocess.run(
            [CORE_PATH, command],
            input=text.encode(),
            capture_output=True,
            check=True,
            timeout=CORE_SECONDS,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        logger.warning("jyt-core %s failed, so Python does the work: %s", command, e)
        return None
