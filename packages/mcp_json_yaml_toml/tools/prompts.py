"""Prompts about a data file."""

from __future__ import annotations

from fastmcp.prompts import prompt

from mcp_json_yaml_toml.tools.schema import skill_text


@prompt
def explain_config(file_path: str) -> str:
    """Produce a natural-language prompt that requests an analysis of a data file.

    The generated prompt asks an assistant to:
    1. Identify the file format (JSON, YAML, TOML).
    2. Summarize the file's key sections and their purpose.
    3. Highlight critical values and likely mistakes.
    4. Check adherence to an available schema, if one exists.

    Parameters:
        file_path (str): Path to the data file to be analyzed.

    Returns:
        prompt (str): A formatted prompt string referring to the provided file path.
    """
    return f"""Please analyze and explain the data file at '{file_path}'.

    1. Identify the file format (JSON, YAML, TOML).
    2. Summarize the key sections and their purpose.
    3. Highlight any critical values or likely mistakes.
    4. If a schema is available, check if the file adheres to it.
    """


@prompt
def suggest_improvements(file_path: str) -> str:
    """Generate a prompt to suggest improvements for a data file."""
    return f"""Please review the data file at '{file_path}' and suggest improvements.

    Consider:
    1. Security best practices (e.g., exposed secrets).
    2. Performance optimizations.
    3. Readability and structure (e.g., comments, organization).
    4. Redundant or deprecated keys.
    """


@prompt
def convert_to_schema(file_path: str) -> str:
    """Write a schema for a data file, and connect it so that the file is checked."""
    return f"""Write a JSON Schema for the data file at '{file_path}', as [this guide](https://json-schema.org/learn/getting-started-step-by-step) shows. Then connect it to your project, or to the projects that share it, with the playbook below.

{skill_text("setup-schemas")}"""
