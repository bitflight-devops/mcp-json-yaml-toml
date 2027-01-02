"""The ``data_schema`` tool -- unified schema operations."""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

from fastmcp.prompts import prompt
from pydantic import Field, TypeAdapter

from mcp_json_yaml_toml.backends.core import CoreError, schema_named_in
from mcp_json_yaml_toml.config import require_format_enabled
from mcp_json_yaml_toml.errors import InputError
from mcp_json_yaml_toml.formats.base import detect_file_format, full_path
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.config_file import load_config
from mcp_json_yaml_toml.schemas.git_files import FETCH_SECONDS, GitLookup, followed_url
from mcp_json_yaml_toml.schemas.loading import normalize_schema_url, resolve_reference
from mcp_json_yaml_toml.schemas.lookup import Catalogs, Fit, decide
from mcp_json_yaml_toml.schemas.manager import (
    download_problem,
    name_problems,
    needs_download,
    shown_address,
)
from mcp_json_yaml_toml.schemas.messages import (
    address_of,
    implied_note,
    list_places,
    several_schemas_message,
)
from mcp_json_yaml_toml.schemas.models import SchemaInfo, UnusableSchemaError
from mcp_json_yaml_toml.schemas.refresh import WAY_OUT, refresh_saved
from mcp_json_yaml_toml.schemas.survey import take_survey
from mcp_json_yaml_toml.services.file_check import CALL_SECONDS, check_data_file
from mcp_json_yaml_toml.services.next_steps import next_steps
from mcp_json_yaml_toml.tools.registration import agent_tool

if TYPE_CHECKING:
    from collections.abc import Callable

    from mcp_json_yaml_toml.schemas.lookup import KnownSchema
    from mcp_json_yaml_toml.schemas.manager import SchemaManager
    from mcp_json_yaml_toml.schemas.refresh import Answer
    from mcp_json_yaml_toml.schemas.survey import Survey
    from mcp_json_yaml_toml.services.file_check import FileCheck

# The tool gives up after 60 seconds, and Git servers can have 30 of them
NAME_SECONDS = 20

SCHEMA_REPLY = TypeAdapter(SchemaInfo)
MAX_FOUND_SCHEMAS = 10
MAX_FOUND_PATTERNS = 5
MAX_FOUND_NAMES = 100
SKILLS = Path(__file__).parents[1] / "skills"


def handle_schema_validate(
    file_path: str | None,
    schema_path: str | None,
    schema_url: str | None,
    document_index: int | None,
    schema_manager: SchemaManager,
) -> dict[str, Any]:
    """Handle validate action.

    That a file parses and that it fits a schema are two results, and only a schema check
    can say "valid".
    """
    if not file_path:
        raise InputError("file_path required for validate action")
    if schema_url and schema_path:
        raise InputError("Use schema_url or schema_path, not both")
    path = full_path(file_path)
    file_format = detect_file_format(path)
    require_format_enabled(file_format)
    checked = check_data_file(
        path,
        schema_manager,
        schema_url=schema_url,
        schema_file=full_path(schema_path).resolve() if schema_path else None,
        document=document_index,
    )
    reply: dict[str, Any] = {"file": str(path), "format": file_format}
    if checked.report and not checked.report.is_unread:
        reply["parses"] = not checked.report.broken
        if checked.report.broken:
            reply["parse_error"] = "\n".join(checked.report.broken)
    reply["schema_check"] = checked.result
    if checked.message:
        reply["schema_message"] = checked.message
    reply |= schema_fields(checked)
    if notes := checked.notes():
        reply["note"] = "\n".join(notes)
    return reply


def schema_fields(checked: FileCheck) -> dict[str, Any]:
    """Describe the schema that a file was checked with, and the search for it."""
    found = checked.found
    fields: dict[str, Any] = {}
    if checked.schema:
        fields["schema_info"] = SCHEMA_REPLY.dump_python(checked.schema)
    if checked.schema_file:
        fields["schema_file"] = str(checked.schema_file)
    elif checked.report and checked.report.verdict and not checked.schema:
        fields["schemas_found"] = len(found.schemas)
    if found.unavailable and implied_note(checked.path, found):
        fields["not_searched"] = list_places(name_problems(found.unavailable))
    return fields | found.notes


def handle_schema_scan(
    search_paths: list[str] | None, max_depth: int, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle scan action."""
    if not search_paths:
        raise InputError("search_paths required for scan action")
    paths = [Path(p).expanduser().resolve() for p in search_paths]
    discovered, not_trusted = schema_manager.scan_for_schema_dirs(
        paths, max_depth=max_depth
    )
    result: dict[str, Any] = {
        "success": True,
        "action": "scan",
        "discovered_count": len(discovered),
        "discovered_dirs": [str(p) for p in discovered],
    }
    if not_trusted:
        result["dirs_not_trusted"] = not_trusted
    return result


def handle_schema_add_dir(
    path: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle add_dir action."""
    if not path:
        raise InputError("path required for add_dir action")
    dir_path = Path(path).expanduser().resolve()
    if not dir_path.exists():
        raise InputError(f"Directory not found: {path}")
    if not dir_path.is_dir():
        raise InputError(f"Not a directory: {path}")

    schema_manager.add_custom_dir(dir_path)
    return {
        "success": True,
        "action": "add_dir",
        "directory": str(dir_path),
        "message": "Directory added to schema cache locations",
    }


def handle_schema_add_catalog(
    name: str | None, uri: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle add_catalog action."""
    if not name or not uri:
        raise InputError("name and uri required for add_catalog action")
    try:
        saved_uri = schema_manager.add_custom_catalog(name, uri)
    except ValueError as e:
        raise InputError(str(e)) from e
    message = "Custom catalog added"
    catalog = schema_manager.load_catalog(saved_uri)
    _, error = schema_manager.failed_catalog_requests.get(saved_uri, (0.0, None))
    if catalog is None:
        message += ", but it could not be loaded"
    elif error:
        message += (
            ", but it could not be loaded now, so the saved copy counts: "
            f"{download_problem(error)}"
        )
    return {
        "success": True,
        "action": "add_catalog",
        "name": name,
        "uri": shown_address(saved_uri),
        "message": message,
    }


def handle_schema_associate(
    file_path: str | None,
    schema_url: str | None,
    schema_name: str | None,
    schema_manager: SchemaManager,
) -> dict[str, Any]:
    """Handle associate action, which saves a user schema association."""
    if not file_path:
        raise InputError("file_path required for associate action")
    file_path_obj = full_path(file_path)

    url, missed = schema_url, ""
    if not url and schema_name:
        url, missed = find_by_name(schema_name, file_path_obj, schema_manager)
    if not url:
        raise InputError("Either schema_url or schema_name must be provided")

    # Before it saves, because there is no answer without the program
    schema_named = schema_named_in(file_path_obj, NAME_SECONDS)
    schema_manager.add_file_association(file_path_obj, url, schema_name)
    message = "User schema association saved"
    if first := what_counts_first(file_path_obj, schema_named, schema_manager):
        message += f", but it has no effect, because this counts first: {first}"
    return {
        "success": True,
        "action": "associate",
        "file": str(file_path_obj),
        "schema_name": schema_name or "unknown",
        "schema_url": url,
        "message": message,
    } | ({"not_searched": missed} if missed else {})


def what_counts_first(
    file: Path, schema_named: str | None, schema_manager: SchemaManager
) -> str:
    """Name what counts for a file before the schema that is saved for it, if anything."""
    git_lookup = GitLookup(schema_manager.git_files, time.monotonic() + FETCH_SECONDS)
    catalogs = Catalogs(file, git_lookup)
    step = decide(schema_manager.steps(file, schema_named, None, catalogs))
    if any(schema.is_outside for schema in step.chosen()):
        return ""
    if step.stop:
        return step.stop.why
    schemas = [catalogs.locate(schema) for schema in step.chosen()]
    if len(schemas) > 1:
        return several_schemas_message(file, schemas)
    [schema] = schemas
    problem = f": {schema.problem}" if schema.problem else ""
    return f"{schema.name} ({address_of(schema)}){problem}"


def find_by_name(
    name: str, file: Path, schema_manager: SchemaManager
) -> tuple[str, str]:
    """Find the address of the known schema with a name.

    Returns:
        The address, and the places that could not be read, where another schema can have
        the same name.

    Raises:
        InputError: If no schema has the name, several do, or it cannot be used.
    """
    # Of the folder, because the file can name the same schema at another version
    folder = file.resolve().parent
    survey = take_survey(schema_manager, folder, None, everywhere=True)
    named: dict[str, SchemaInfo] = {}
    for known in survey.known:
        if known.schema.name == name:
            # The nearest one, because a file: address works only on its own computer
            address = normalize_schema_url(followed_url(known.schema))
            named.setdefault(address, known.schema)
    missed = not_searched(file, survey)
    if not named:
        raise InputError(
            f"No known schema has the name '{name}'. data_schema with action=\"find\" "
            f"searches for words{f'. Not searched: {missed}' if missed else ''}"
        )
    if len(named) > 1:
        listed = "; ".join(
            address_of(replace(survey.located(schema), url=followed_url(schema)))
            for schema in named.values()
        )
        raise InputError(
            f"{len(named)} schemas have the name '{name}', so none was saved. Pass the "
            f"schema_url of one: {listed}"
        )
    [known] = named.values()
    url = followed_url(known)
    # As the saved association will lead to it, also to a file outside the project
    saved = replace(known, url=resolve_reference(url, file), source="user")
    git_lookup = GitLookup(schema_manager.git_files, time.monotonic() + FETCH_SECONDS)
    located = Catalogs(file, git_lookup).locate(saved)
    schema = replace(located, source=known.source)
    schema = schema_manager.with_copy(schema, git_lookup)
    try:
        # A download can fail now and work later
        if not needs_download(schema):
            schema_manager.get_schema_path(schema)
    except UnusableSchemaError as e:
        message = f"'{name}' cannot be used ({address_of(schema)}): {e}"
        raise InputError(message) from e
    return url, missed


def handle_schema_disassociate(
    file_path: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle disassociate action, which removes a user schema association."""
    if not file_path:
        raise InputError("file_path required for disassociate action")
    file_path_obj = full_path(file_path, must_exist=False)
    removed = schema_manager.remove_file_association(file_path_obj)
    return {
        "success": True,
        "action": "disassociate",
        "file": str(file_path_obj),
        "removed": removed,
        "message": "User schema association removed"
        if removed
        else "No user schema association found",
    }


def handle_schema_find(
    file_path: str | None, schema_name: str | None, schema_manager: SchemaManager
) -> dict[str, Any]:
    """Handle find action: the schemas for a file or folder, or a search for words."""
    words = (schema_name or "").strip()
    if not file_path and not words:
        raise InputError(
            "find needs file_path, to list the schemas that fit a file, or schema_name, "
            "to search for a tool or format"
        )
    place = full_path(file_path, must_exist=False) if file_path else None
    file = None if place is None or place.is_dir() else place
    schema_named = schema_named_in(file, NAME_SECONDS) if file else None
    survey = take_survey(schema_manager, place, schema_named, everywhere=bool(words))
    found = survey.listed(words)
    shown, others = first_of_each_kind(found)
    listed = [
        replace(
            one,
            schema=schema_manager.with_copy(
                survey.located(one.schema), survey.git_lookup
            ),
        )
        for one in shown
    ]

    result: dict[str, Any] = {
        "success": True,
        "action": "find",
        "schemas": [found_schema(known, survey.used) for known in listed],
    }
    if file and not words and (why := why_none_is_used(survey, found)):
        result["message"] = why
    if others:
        result["not_listed"] = len(others)
        result["more_names"] = [k.schema.name for k in others[:MAX_FOUND_NAMES]]
    if missed := not_searched(place, survey):
        result["not_searched"] = missed
    schemas = [known.schema for known in listed]
    steps = next_steps(file and file.resolve(), survey, schemas, searched=bool(words))
    return {**result, **survey.notes, "next": steps}


def first_of_each_kind(
    found: list[KnownSchema],
) -> tuple[list[KnownSchema], list[KnownSchema]]:
    """Split a list into what is shown in full and the rest.

    Thousands of public schemas can match a word, so they must not hide those that
    somebody chose, nor the other way round.
    """
    shown, others = [], []
    counts = {True: 0, False: 0}
    for known in found:
        counts[known.schema.implied] += 1
        is_shown = counts[known.schema.implied] <= MAX_FOUND_SCHEMAS
        (shown if is_shown else others).append(known)
    return shown, others


def not_searched(place: Path | None, survey: Survey) -> str:
    """Name the places of schemas that a search could not read, each with the reason."""
    problems = name_problems(survey.missed)
    problems += [f"{address_of(place)}: {place.problem}" for place in survey.unread]
    if place is None:
        problems.append("The catalogs of a project: pass file_path to search them too")
    return "; ".join(problems)


def found_schema(known: KnownSchema, used: SchemaInfo | None) -> dict[str, Any]:
    """Describe a schema that a search found."""
    schema = SCHEMA_REPLY.dump_python(known.schema)
    row = {"name": schema.pop("name")}
    if used and known.schema.url == used.url:
        row["used"] = True
    elif known.fit == Fit.NONE:
        # Nothing links it to the file
        del schema["implied"]
    row |= schema
    if known.patterns not in ([], [known.schema.pattern]):
        row["files"] = known.patterns[:MAX_FOUND_PATTERNS]
    return row


def why_none_is_used(survey: Survey, found: list[KnownSchema]) -> str:
    """Say why a file has none of the schemas that fit it, or return empty text."""
    if place := survey.blocked_by:
        return (
            f"The file has no schema until {place.url} can be read, because that counts "
            "first"
        )
    if len(survey.chosen) > 1:
        # Two entries can lead to the same one, by different tags or branches
        equal = {schema.url for schema in survey.chosen}
        count = sum(known.schema.url in equal for known in found)
        return f"The first {count} schemas fit the file equally, so it has none of them"
    return survey.stop.why if survey.stop else ""


def handle_schema_refresh(schema_manager: SchemaManager) -> dict[str, Any]:
    """Handle refresh action: fetch new versions of everything that is saved."""
    answers = refresh_saved(schema_manager, CALL_SECONDS)
    not_fetched = by_address(answers, "not fetched")
    return {
        "success": not not_fetched,
        "action": "refresh",
        "new": by_address(answers, "new"),
        "unchanged": sum(answer.result == "unchanged" for answer in answers),
    } | ({"not_fetched": not_fetched, "message": WAY_OUT} if not_fetched else {})


def by_address(answers: list[Answer], result: str) -> dict[str, str]:
    """Get what the answers with a result say. Two addresses can look the same."""
    about: dict[str, list[str]] = {}
    for answer in answers:
        if answer.result == result:
            about.setdefault(answer.address, []).append(answer.about)
    return {address: "; ".join(texts) for address, texts in about.items()}


def handle_schema_list(schema_manager: SchemaManager) -> dict[str, Any]:
    """Handle list action."""
    config = load_config(schema_manager.config_path)
    catalogs = config.custom_catalogs.items()
    config.custom_catalogs = {name: shown_address(uri) for name, uri in catalogs}
    return {"success": True, "action": "list", "config": config}


@agent_tool(
    timeout=60.0,
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def data_schema(
    action: Annotated[
        Literal[
            "validate",
            "scan",
            "add_dir",
            "add_catalog",
            "associate",
            "disassociate",
            "list",
            "find",
            "refresh",
        ],
        Field(
            description="Action: validate, scan, add_dir, add_catalog, associate, disassociate, list, find, or refresh"
        ),
    ],
    file_path: Annotated[
        str | None,
        Field(
            description="Path to file (for validate/associate/disassociate actions). For "
            "find: the file that needs a schema, which need not exist yet, or a folder, "
            "for the schemas of its project"
        ),
    ] = None,
    schema_path: Annotated[
        str | None, Field(description="Path to schema file (for validate action)")
    ] = None,
    document_index: Annotated[
        int | None,
        Field(
            description="For validate: check only this document of a YAML file that has "
            "several, from 0. With schema_path, each can have a schema of its own",
            ge=0,
        ),
    ] = None,
    schema_url: Annotated[
        str | None,
        Field(
            description="Schema URL (for associate action, and for validate to use it once). In a Git repository: git+https://host/team/repository.git#version:path"
        ),
    ] = None,
    schema_name: Annotated[
        str | None,
        Field(
            description="For find: words, such as the name of a tool or format. For associate: the exact name from find"
        ),
    ] = None,
    search_paths: Annotated[
        list[str] | None, Field(description="Paths to scan (for scan action)")
    ] = None,
    path: Annotated[
        str | None, Field(description="Directory path (for add_dir action)")
    ] = None,
    name: Annotated[
        str | None, Field(description="Catalog name (for add_catalog action)")
    ] = None,
    uri: Annotated[
        str | None, Field(description="Catalog URI (for add_catalog action)")
    ] = None,
    max_depth: Annotated[
        int, Field(description="Max search depth (for scan action)")
    ] = 5,
) -> dict[str, Any]:
    """Unified schema operations tool.

    Actions:
    - validate: Check that a file parses, and that it fits its schema
    - scan: Recursively search for schema directories
    - add_dir: Add custom schema directory
    - add_catalog: Add custom schema catalog
    - associate: Save a user schema association, by schema URL or name
    - disassociate: Remove a file's user schema association
    - list: Show the saved settings. For schemas, use find
    - find: List the schemas that fit a file, or search the known schemas. The reply
      says where each link to the file is written, and how to view and assign a schema
    - refresh: Fetch new versions of all schemas, schema catalogs, and shared catalogs that
      are saved on this computer. The reply says what is new and what could not be fetched

    Example calls:
      - action="validate", file_path="config.json"
      - action="associate", file_path=".gitlab-ci.yml", schema_name="gitlab-ci"
      - action="disassociate", file_path=".gitlab-ci.yml"
      - action="find", file_path="data/version.json"
      - action="find", file_path="deploy/app.yaml", schema_name="docker compose"
      - action="list"
    """
    handlers: dict[str, Callable[[], dict[str, Any]]] = {
        "validate": lambda: handle_schema_validate(
            file_path, schema_path, schema_url, document_index, schema_manager
        ),
        "scan": lambda: handle_schema_scan(search_paths, max_depth, schema_manager),
        "add_dir": lambda: handle_schema_add_dir(path, schema_manager),
        "add_catalog": lambda: handle_schema_add_catalog(name, uri, schema_manager),
        "associate": lambda: handle_schema_associate(
            file_path, schema_url, schema_name, schema_manager
        ),
        "disassociate": lambda: handle_schema_disassociate(file_path, schema_manager),
        "list": lambda: handle_schema_list(schema_manager),
        "find": lambda: handle_schema_find(file_path, schema_name, schema_manager),
        "refresh": lambda: handle_schema_refresh(schema_manager),
    }
    try:
        return handlers[action]()
    except CoreError as e:
        raise InputError(str(e)) from e


def skill_text(name: str) -> str:
    """Read the steps of a skill, without its frontmatter."""
    skill = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    return skill.split("---\n", 2)[2].strip()


@prompt
def setup_jyt() -> str:
    """Set up the checks of this project's data files, option by option."""
    # Not every client lets the agent read the playbook as a resource
    return f"{skill_text('setup-jyt')}\n\n{skill_text('setup-schemas')}"


@prompt
def setup_schemas() -> str:
    """Give each data file of this project its schema, the first time or again."""
    return skill_text("setup-schemas")
