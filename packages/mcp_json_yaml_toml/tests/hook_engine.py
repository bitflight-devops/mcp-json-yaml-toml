"""What the check after an edit finds with a schema, without the last commit."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.formats.base import MultiDocumentYaml
from mcp_json_yaml_toml.services.file_versions import read_version
from mcp_json_yaml_toml.services.schema_validation import (
    describe_error,
    find_problems_and_gap,
    read_validator,
)
from mcp_json_yaml_toml.services.union_errors import UnionErrors

if TYPE_CHECKING:
    from pathlib import Path


def judge(path: Path, schema: Any) -> tuple[str, str]:
    """Check all of a file, and return the result and the errors."""
    schema_file = path.with_name("rules.schema.json")
    schema_file.write_text(json.dumps(schema), encoding="utf-8")
    data = read_version(path, path.read_bytes()).data
    validator = read_validator(schema_file)
    found = [
        find_problems_and_gap(validator, document, schema_file)
        for document in (data if isinstance(data, MultiDocumentYaml) else [data])
    ]
    errors = [error for part, _, _ in found for error in part]
    causes = UnionErrors(validator.schema).explain_all(errors)
    if errors:
        return "invalid", "; ".join(map(describe_error, causes))
    is_open = any(undecided or gap for _, undecided, gap in found)
    return ("not checked" if is_open else "valid"), ""
