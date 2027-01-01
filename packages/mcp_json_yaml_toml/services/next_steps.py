"""What an agent can do with the schemas that a search found."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_json_yaml_toml.schemas.catalog_files import SIDE_FILE_PATH
from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.loading import exact_glob
from mcp_json_yaml_toml.schemas.lookup import (
    catalog_to_edit,
    equal_entries,
    top_of_project,
)
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.models import SchemaInfo
    from mcp_json_yaml_toml.schemas.survey import Survey

__all__ = ["next_steps"]


SEARCH = {"search": "This call with the name of a tool or format as schema_name"}
NEW_CATALOG = (
    '{"$schema": "https://www.schemastore.org/schema-catalog.json", "version": 1, '
    '"schemas": [<entry>]}'
)
NO_PROJECT = (
    "An entry in .schemas/catalog.json counts for the folder that holds .schemas, and for "
    "all folders in it. Which folder that is for this project is not known: apart from "
    "the home folder, no folder above this file has a .git or such a catalog that can be "
    "used"
)
EDIT_SHARED = (
    "named_by of a schema with the source shared is a catalog in another repository. An "
    "edit there counts for each project that has the catalog, up to an hour after the tag "
    "or branch that the project names has the edit"
)
WRONG_ONES_FIT = (
    "A file can also fit the schema of another tool, so validate cannot say which one is "
    "right"
)
FILE_AS_URL = (
    "A call does not look for an address in the folders outside the project. For a schema "
    "with a file and the source computer, user, or added, pass that file as schema_url"
)
FOLLOW_A_TAG = (
    "A url with a commit ID stays at that commit. To follow its tag or branch, write the "
    "text of follows in place of the ID"
)


def next_steps(
    file: Path | None, survey: Survey, schemas: list[SchemaInfo], *, searched: bool
) -> dict[str, Any]:
    """Describe the calls and edits that can follow a search.

    Args:
        file: The file that needs a schema, if the search was for one.
        survey: What the search found.
        schemas: The schemas that the reply lists.
        searched: Whether the search was for words.
    """
    search = {} if searched else SEARCH
    follows = any(schema.follows for schema in schemas)
    version = {"version": FOLLOW_A_TAG} if follows else {}
    is_outside = any(schema.is_outside and schema.file for schema in schemas)
    how_to_view = f"{FILE_AS_URL}. {WRONG_ONES_FIT}" if is_outside else WRONG_ONES_FIT
    if file is None:
        return {
            "view": 'data with data_type="schema", the url of a schema as schema_url, '
            f"and the file that needs a schema as file_path. {how_to_view}",
            **search,
            "assign": "This action with the file that needs a schema as file_path has "
            "the steps",
            **version,
        }
    view = (
        'data with data_type="schema", this file_path, and the url of a schema as '
        "schema_url"
    )
    check = 'data_schema with action="validate" and only this file_path'
    if "server" in survey.sources:
        # No association counts before the schema that the server has for a side file
        return {"view": view, "check": check}
    steps: dict[str, Any] = {"view": f"{view}. {how_to_view}", **search}
    if catalog := catalog_to_edit(file.parent):
        steps["list"] = (
            f"This action with {catalog.parents[1]} as file_path and no schema_name "
            "lists the schemas that the project has for any file, also shared ones"
        )
        steps["assign_for_everyone"] = catalog_entry(file, catalog, survey, schemas)
        has_other_folder = any(one.source == "computer" for one in survey.chosen)
        if has_other_folder and (folder := top_of_project(file.parent)):
            steps["leave_out_other_folders"] = (
                f'"root": true in {folder / SIDE_FILE_PATH} ends the search there for all '
                f"files in {folder}. No .schemas folder further up counts then, and not "
                "the one in the home folder"
            )
    else:
        steps["assign_for_everyone"] = NO_PROJECT
    if any(schema.source == "shared" for schema in schemas):
        steps["assign_for_all_projects"] = EDIT_SHARED
    needs_file = "" if file.exists() else "Once the file exists: "
    steps["assign_on_this_computer"] = (
        f'{needs_file}data_schema with action="associate", this file_path, and the '
        "url of a schema as schema_url. It has no effect while the file or the project "
        "names a schema for the file, and the command check leaves it out"
    )
    steps |= version
    steps["check"] = (
        f"{needs_file}{check}. source and named_by in schema_info then name your "
        "assignment"
    )
    return steps


def catalog_entry(
    file: Path, catalog: Path, survey: Survey, schemas: list[SchemaInfo]
) -> dict[str, Any]:
    """Describe the entry that gives a file its schema, and what keeps it from that."""
    name = file.relative_to(catalog.parents[1])
    notes = []
    if not file_exists(catalog):
        notes.append(f"This file does not exist yet. Its format is {NEW_CATALOG}")
    else:
        try:
            equal = equal_entries(name, catalog)
        except UnusableSchemaError as e:
            notes.append(f"No entry of this file counts until it is corrected: {e}")
        else:
            if equal:
                notes.append(
                    "Entries here that already fit the file as closely as a new one: "
                    f"{', '.join(equal)}. While two do that name different schemas, the "
                    "file has no schema. An entry can leave the file out: !(a|b).json in "
                    "a pattern stands for all .json files but a.json and b.json. If the "
                    "entry goes, its other files lose their schema"
                )
    if "content" in survey.sources:
        notes.append(
            "The file names its schema itself, and that counts before any entry. Change "
            "it there, or remove it"
        )
    if "\\" in name.as_posix():
        notes.append(
            "No pattern can write the backslash in the name. The ? in its place also "
            "fits every other character there"
        )
    if any(schema.url.startswith("file:") for schema in schemas):
        notes.append(
            "A file: url works only on this computer. For a schema in the project, "
            f"write its path from {catalog.parent}, or the $id of a file in that folder"
        )
    entry = {
        "name": "<name>",
        "description": "<description>",
        "url": "<url>",
        "fileMatch": [exact_glob(name)],
    }
    step: dict[str, Any] = {"add_to_schemas_in": str(catalog), "entry": entry}
    return step | ({"notes": notes} if notes else {})
