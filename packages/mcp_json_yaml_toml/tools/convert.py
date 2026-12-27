"""The ``data_convert`` and ``data_merge`` tools -- format conversion and file merging."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp.exceptions import ToolError
from fastmcp.tools import tool
from pydantic import Field

from mcp_json_yaml_toml.backends.base import FormatType, YQExecutionError
from mcp_json_yaml_toml.backends.yq import execute_yq, load_documents
from mcp_json_yaml_toml.config import require_format_enabled, validate_format
from mcp_json_yaml_toml.formats.base import _detect_file_format, resolve_file_path
from mcp_json_yaml_toml.models.responses import ConvertResponse, MergeResponse
from mcp_json_yaml_toml.toml_utils import dump_toml, key_text
from mcp_json_yaml_toml.yaml_utils import dump_yaml


def _convert(path: Path, input_format: FormatType, output_format: FormatType) -> str:
    """Return a file's content in another format.

    Raises:
        ToolError: If the output format cannot hold the file's documents.
        TypeError: If TOML is requested for a file with a list as a key.
        ValueError: If the file has a value TOML cannot store.
        YQExecutionError: If the file cannot be parsed or converted.
    """
    if output_format == FormatType.TOML:
        return dump_toml(_load_mapping(path, input_format))
    if input_format == FormatType.YAML and output_format == FormatType.JSON:
        document_count = len(load_documents(path, input_format))
        if document_count > 1:
            raise ToolError(
                f"Conversion failed: {path} has {document_count} YAML documents, but "
                "a JSON file holds one. Use data_query with document_index to read one."
            )
    return execute_yq(
        ".", input_file=path, input_format=input_format, output_format=output_format
    ).stdout


def _load_mapping(path: Path, input_format: FormatType) -> dict[Any, Any]:
    """Load a file whose top level is a mapping. An empty file is an empty mapping.

    Raises:
        ToolError: If the file has several documents or another top-level type.
    """
    documents = load_documents(path, input_format)
    if len(documents) > 1:
        raise ToolError(
            f"{path} has {len(documents)} documents, but this needs exactly one"
        )
    data = documents[0] if documents else None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ToolError(f"{path} must have a mapping at the top level")
    return data


def _serialize(data: dict[Any, Any], output_format: FormatType) -> str:
    """Write data in the output format.

    Raises:
        TypeError: If TOML is requested for data with a list as a key.
        ValueError: If TOML is requested for data it cannot store.
        YQExecutionError: If yq fails.
    """
    if output_format == FormatType.TOML:
        return dump_toml(data)
    return execute_yq(
        ".",
        input_data=dump_yaml(data),
        input_format=FormatType.YAML,
        output_format=output_format,
    ).stdout


def _deep_merge(base: dict[Any, Any], overlay: dict[Any, Any]) -> dict[Any, Any]:
    """Merge overlay into base. Nested mappings merge; other values are replaced.

    Keys match by their text, because YAML's ``1`` is ``"1"`` in JSON and TOML.
    """
    merged = dict(base)
    base_keys = {key_text(key): key for key in base}
    for overlay_key, value in overlay.items():
        key = base_keys.get(key_text(overlay_key), overlay_key)
        current = merged.get(key)
        merged[key] = (
            _deep_merge(current, value)
            if isinstance(current, dict) and isinstance(value, dict)
            else value
        )
    return merged


@tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def data_convert(
    file_path: Annotated[str, Field(description="Path to source file")],
    output_format: Annotated[
        Literal["json", "yaml", "toml"],
        Field(description="Target format to convert to"),
    ],
    output_file: Annotated[
        str | None,
        Field(
            description="Optional output file path (if not provided, returns converted content)"
        ),
    ] = None,
) -> ConvertResponse:
    """Convert file format.

    Use when you need to transform a file from one format (JSON, YAML, TOML) to another.

    Output contract: Returns {"success": bool, "result": str, ...} or writes to file.
    Side effects: Writes to output_file if provided.
    Failure modes: FileNotFoundError if input missing. ToolError if formats same, conversion fails, or
    the data has a value TOML cannot store (null, or a top level that is not a mapping).
    """
    path = resolve_file_path(file_path)

    # Detect input format
    input_format = _detect_file_format(path)
    require_format_enabled(input_format)

    # Validate output format
    output_fmt: FormatType = validate_format(output_format)

    if input_format == output_fmt:
        raise ToolError(f"Input and output formats are the same: {input_format}")

    try:
        content = _convert(path, input_format, output_fmt)
    except (YQExecutionError, TypeError, ValueError) as e:
        raise ToolError(f"Conversion failed: {e}") from e

    # Write to file if requested
    if output_file:
        out_path = Path(output_file).expanduser().resolve()
        out_path.write_text(content, encoding="utf-8")
        return ConvertResponse(
            success=True,
            input_file=str(path),
            output_file=str(out_path),
            input_format=input_format,
            output_format=output_fmt,
            message=f"Converted {input_format} to {output_fmt}",
        )
    return ConvertResponse(
        success=True,
        input_file=str(path),
        input_format=input_format,
        output_format=output_fmt,
        result=content,
    )


@tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def data_merge(
    file_path1: Annotated[str, Field(description="Path to first file (base)")],
    file_path2: Annotated[str, Field(description="Path to second file (overlay)")],
    output_format: Annotated[
        Literal["json", "yaml", "toml"] | None,
        Field(description="Output format (defaults to format of first file)"),
    ] = None,
    output_file: Annotated[
        str | None,
        Field(
            description="Optional output file path (if not provided, returns merged content)"
        ),
    ] = None,
) -> MergeResponse:
    """Merge two files into a single deep-merged configuration.

    Performs a deep merge where values from the second (overlay) file override or extend
    those in the first (base) file. If output_file is provided the merged result is written
    to that path; otherwise the merged content is returned in the response.

    Parameters:
        file_path1 (str): Path to the base file.
        file_path2 (str): Path to the overlay file whose values override the base.
        output_format (str | None): Desired output format: "json", "yaml", or "toml". Defaults to the format of the first file.
        output_file (str | None): Optional path to write the merged output. When omitted, merged content is returned.

    Returns:
        MergeResponse with "success", "file1", "file2", "output_format",
        and either "result" (merged content) or "output_file" (written path).

    Raises:
        ToolError: If an input file is missing, its format is not enabled, the output format is invalid, or the merge fails.
    """
    path1 = resolve_file_path(file_path1)
    path2 = resolve_file_path(file_path2)

    # Detect formats
    format1 = _detect_file_format(path1)
    format2 = _detect_file_format(path2)

    require_format_enabled(format1)
    require_format_enabled(format2)

    # Determine output format
    output_fmt = validate_format(output_format or format1.value)

    try:
        merged = _deep_merge(
            _load_mapping(path1, format1), _load_mapping(path2, format2)
        )
        merged_content = _serialize(merged, output_fmt)
    except (YQExecutionError, TypeError, ValueError) as e:
        raise ToolError(f"Merge failed: {e}") from e

    # Write to file if requested
    if output_file:
        out_path = Path(output_file).expanduser().resolve()
        out_path.write_text(merged_content, encoding="utf-8")
        return MergeResponse(
            success=True,
            file1=str(path1),
            file2=str(path2),
            output_file=str(out_path),
            output_format=output_fmt,
            message="Files merged successfully",
        )
    return MergeResponse(
        success=True,
        file1=str(path1),
        file2=str(path2),
        output_format=output_fmt,
        result=merged_content,
    )
