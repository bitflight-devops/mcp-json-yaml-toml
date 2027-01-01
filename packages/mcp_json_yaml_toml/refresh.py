"""The command ``mcp-json-yaml-toml refresh``."""

from __future__ import annotations

from mcp_json_yaml_toml.check import show_any_character
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.refresh import WAY_OUT, refresh_saved

__all__ = ["refresh_schemas"]


def refresh_schemas() -> int:
    """Fetch new versions of everything that is saved, and print what is new and what failed.

    Returns:
        The exit code: 1 if something could not be fetched.
    """
    show_any_character()
    answers = refresh_saved(schema_manager)
    results = [answer.result for answer in answers]
    for result, start in (("new", "New"), ("not fetched", "Could not be fetched")):
        for answer in answers:
            if answer.result == result:
                print(f"{start}: {answer.address}: {answer.about}")
    if "not fetched" in results:
        print(WAY_OUT)
    listed = ", ".join(
        f"{results.count(result)} {result}"
        for result in ("new", "unchanged", "not fetched")
        if result in results
    )
    addresses = "address" if len(answers) == 1 else "addresses"
    print(f"{len(answers)} saved {addresses}{listed and f': {listed}'}.")
    return int("not fetched" in results)
