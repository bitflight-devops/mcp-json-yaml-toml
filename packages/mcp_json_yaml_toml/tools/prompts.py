"""Prompts about a configuration file."""

from __future__ import annotations

from fastmcp.prompts import prompt


@prompt
def explain_config(file_path: str) -> str:
    """Produce a natural-language prompt that requests an analysis of a configuration file.

    The generated prompt asks an assistant to:
    1. Identify the file format (JSON, YAML, TOML).
    2. Summarize the file's key sections and their purpose.
    3. Highlight critical settings and potential misconfigurations.
    4. Check adherence to an available schema, if one exists.

    Parameters:
        file_path (str): Path to the configuration file to be analyzed.

    Returns:
        prompt (str): A formatted prompt string referring to the provided file path.
    """
    return f"""Please analyze and explain the configuration file at '{file_path}'.

    1. Identify the file format (JSON, YAML, TOML).
    2. Summarize the key sections and their purpose.
    3. Highlight any critical settings or potential misconfigurations.
    4. If a schema is available, check if the config adheres to it.
    """


@prompt
def suggest_improvements(file_path: str) -> str:
    """Generate a prompt to suggest improvements for a configuration file."""
    return f"""Please review the configuration file at '{file_path}' and suggest improvements.

    Consider:
    1. Security best practices (e.g., exposed secrets).
    2. Performance optimizations.
    3. Readability and structure (e.g., comments, organization).
    4. Redundant or deprecated settings.
    """


@prompt
def convert_to_schema(file_path: str) -> str:
    """Generate a prompt to create a JSON schema from a configuration file."""
    return f"""Please generate a JSON schema based on the configuration file at '{file_path}'.

    1. Infer types for all fields.
    2. Mark fields as required or optional based on common patterns.
    3. Add descriptions for fields where the purpose is clear.
    4. Use standard JSON Schema Draft 7 or later.
    """
