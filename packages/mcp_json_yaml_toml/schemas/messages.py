"""What replies say about the choice of a schema.

It is how a schema was found, why there is none, and how to choose one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mcp_json_yaml_toml.schemas.manager import name_problems

if TYPE_CHECKING:
    from pathlib import Path

    from mcp_json_yaml_toml.schemas.models import FoundSchemas, SchemaInfo, SearchNotes

MAX_SCHEMAS = 20

MAX_DESCRIPTION_CHARS = 200
MAX_PLACES = 3
MAX_PLACE_CHARS = 300


def cut_middle(text: str, limit: int) -> str:
    """Cut the middle out of a long text."""
    half = limit // 2
    return text if len(text) <= limit else f"{text[:half]} [...] {text[-half:]}"


def address_of(schema: SchemaInfo) -> str:
    """Get the address of a schema, and the place that names it for the file, if any."""
    named_by = f", named by {schema.named_by}" if schema.named_by else ""
    return f"{place_of(schema.url, schema.file)}{named_by}"


def place_of(url: str, file: str) -> str:
    """Get the address of a schema, and the file that has it, if one is known."""
    return f"{url}, in {file}" if file else url


def way_to_choose(path: Path) -> str:
    """Say how to get from a file to its schemas. The reply there has the steps."""
    return (
        "To list, view, search for, or assign a schema: data_schema "
        f'action="find", file_path="{path}"'
    )


def unchecked_schema_message(
    path: Path, schema: SchemaInfo, problem: str, note: str
) -> str:
    """Say why a file's schema was not used, and how to give the file another one.

    Args:
        path: The file.
        schema: The schema.
        problem: Why it was not used.
        note: What ``implied_note`` says about it.
    """
    why = (
        f"{problem.rstrip('.')}. The file is not checked until that is corrected, or "
        "until it has another schema."
    )
    if note:
        return (
            "The implied schema for this file could not be used or looked up: "
            f"{why}\n{note}"
        )
    return (
        f"A schema for this file could not be used or looked up: {schema.name} "
        f"({address_of(schema)}): {why}\n{way_to_choose(path)}"
    )


def several_schemas_message(path: Path, schemas: list[SchemaInfo]) -> str:
    """Say how to choose one of the schemas that fit a file equally, and list them."""
    shown = [
        f"{schema.name} ({address_of(schema)})" for schema in schemas[:MAX_SCHEMAS]
    ]
    if len(schemas) > MAX_SCHEMAS:
        shown.append(f"and {len(schemas) - MAX_SCHEMAS} more")
    listed = "; ".join(shown)
    # The list is at the end, because the check after an edit cuts a long text there
    return (
        f"{len(schemas)} schemas fit this file equally, so none was used.\n"
        f"{way_to_choose(path)}\nThey are: {listed}."
    )


def no_schema_message(
    path: Path, found: FoundSchemas, *, is_unread: bool = False
) -> str:
    """Say why a file has no schema.

    Args:
        path: The file.
        found: What the search for its schema found.
        is_unread: Whether the file is too large to read, so that it can name a schema.
    """
    stop = found.stop
    if stop and stop.source == "content":
        return f"{stop.why}, so its keys and values were not checked"
    if found.unavailable:
        why = f"The file was not checked, and {missed_schema(found.unavailable)}"
    elif is_unread:
        why = (
            "The file was not read, so it is not known whether it names a schema. "
            "No other schema was found"
        )
    elif stop:
        why = "No schema is assigned to this file, so its keys and values were not checked"
    else:
        why = "No schema matches this file's name, so its keys and values were not checked"
    stopped = f" {stop.why}." if stop else ""
    return f"{why}.{stopped}\n{way_to_choose(path)}"


def missed_schema(unavailable: dict[str, str]) -> str:
    """Say that a list of schemas is missing, as the end of a sentence about a file."""
    problems = "; ".join(name_problems(unavailable))
    return (
        "it can have a schema that was not found, because a list of schemas could not "
        f"be loaded ({problems})"
    )


def implied_note(
    path: Path, found: FoundSchemas, *, names_unavailable: bool = True
) -> str:
    """Say what links a file to its implied schema, and how to get to other schemas.

    Args:
        path: The file.
        found: What the search for its schema found. Without an implied schema, the note
            is empty.
        names_unavailable: Whether the note names the lists of schemas that could not be
            loaded. A reply can have them elsewhere.
    """
    if len(found.schemas) != 1 or not found.schemas[0].implied:
        return ""
    [schema] = found.schemas
    others = f"{'at least ' if found.unavailable else ''}{found.candidates - 1}"
    description = cut_middle(schema.description, MAX_DESCRIPTION_CHARS)
    start = f'"{description}", from' if description else "From"
    place = "the editor extension" if schema.source == "ide" else "the public list"
    lines = [
        (
            f"The file {path} associated schema {schema.name} is implied by the pattern "
            f"{schema.pattern}. There are {others} other possible schema it matches."
        ),
        f"{start} {place} {schema.named_by}: {place_of(schema.url, schema.file)}",
        way_to_choose(path),
    ]
    if found.unavailable and names_unavailable:
        lines.append(
            "A list of schemas could not be loaded, so the file can have another schema: "
            f"{list_places(name_problems(found.unavailable))}"
        )
    return "\n".join(lines)


SEARCH_NOTES = {
    "unknown_keys": "Keys that this server does not know have no effect",
    "catalogs_not_trusted": "Catalogs that are not trusted",
    "catalogs_not_read": "Places that could have the schema, and could not be read",
    "left_out": (
        "What assigns a schema to this file is not in its project, and the check leaves "
        "that out"
    ),
    "outside_the_project": (
        "What assigns this schema to the file is not in its project, and the commit check "
        "leaves that out"
    ),
    "copies_only_on_this_computer": (
        "Only this computer has the copy that gives a schema its content, and the commit "
        "check leaves that copy out"
    ),
    "copies_from_cache_dirs": (
        "A copy from MCP_SCHEMA_CACHE_DIRS gives a schema its content"
    ),
}


def search_note(notes: SearchNotes) -> str:
    """Say what a reader has to know about a search. Empty if there is nothing."""
    listed = {
        about: list_places([f"{place}: {text}" for place, text in places.items()])
        for about, places in notes.items()
    }
    return " ".join(f"{SEARCH_NOTES[about]}: {text}." for about, text in listed.items())


def unread_state(places: list[SchemaInfo]) -> str:
    """Say of a side file that it names catalogs or folders that could not be read."""
    listed = list_places([f"{place.url}: {place.problem}" for place in places])
    return (
        "names catalogs or folders that could not be read, and a file that needs one of "
        f"them is not checked: {listed.rstrip('.')}"
    )


def list_places(places: list[str]) -> str:
    """List the first places, each with what is said about it, and count the others."""
    listed = [cut_middle(place, MAX_PLACE_CHARS) for place in places[:MAX_PLACES]]
    if len(places) > MAX_PLACES:
        listed.append(f"and {len(places) - MAX_PLACES} more")
    return "; ".join(listed)
