"""What the search for a schema reads: files, catalogs, addresses, and patterns."""

from __future__ import annotations

import fnmatch
import logging
import os
import re
from operator import itemgetter
from pathlib import Path, PurePath
from typing import TYPE_CHECKING
from urllib.parse import unquote
from urllib.request import url2pathname

import tomlkit
from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object
from tomlkit.exceptions import ParseError, TOMLKitError

from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.models import SchemaCatalog
from mcp_json_yaml_toml.yaml_utils import query_first_document

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from strong_typing.core import Schema

    from mcp_json_yaml_toml.schemas.models import SchemaEntry, SchemaInfo

logger = logging.getLogger(__name__)

NAMES_A_PART = "it names a part of a schema, and only a whole schema can be used"


def parse_catalog(raw_catalog: Schema) -> SchemaCatalog | None:
    """Read a schema catalog from JSON data, or return None if it is not one."""
    try:
        return json_to_object(SchemaCatalog, raw_catalog)
    except (JsonKeyError, JsonTypeError, JsonValueError) as e:
        logger.debug("Failed to parse catalog: %s", e)
        return None


def try_load_local_schema(schema_path: Path) -> Schema | None:
    """Attempt to load a local JSON schema file."""
    try:
        if not schema_path.is_file():  # Reading a pipe could wait forever
            return None
        bytes_data = schema_path.read_bytes()
        if not bytes_data:
            return None
        data = load_json_with_comments(bytes_data)
    except (OSError, ValueError):
        return None

    if isinstance(data, dict) and all(isinstance(k, str) for k in data):
        return data
    return None


def extract_from_json(content: str) -> str | None:
    """Extract $schema from JSON/JSONC content."""
    try:
        data = load_json_with_comments(content)
    except ValueError:
        return None

    url = data.get("$schema") if isinstance(data, dict) else None
    return url if isinstance(url, str) else None


def header_comments(content: str) -> str:
    """Get the comments before the first value of YAML or TOML text, one on each line.

    Only these can name the file's schema, as in YAML and TOML editors. One further
    down can be part of a text value, such as another file in a Kubernetes ConfigMap.
    """
    comments = []
    for line in content.removeprefix("\ufeff").splitlines():
        # A comment or a value can follow the mark that starts a YAML document
        text = re.sub(r"^---(?!\S)", "", line).strip()
        if text.startswith("#"):
            comments.append(text)
        elif text and not text.startswith("%"):
            break
    return "\n".join(comments)


def extract_from_yaml(content: str) -> str | None:
    """Extract $schema from YAML content.

    Supports:
    - A comment at the top: # yaml-language-server: $schema=URL or # $schema: URL
    - Top-level $schema key
    """
    for comment in header_comments(content).splitlines():
        if re.match(
            r"#+(?:\s*yaml-language-server\s*:|\s+\$schema:)", comment, re.IGNORECASE
        ) and (named := re.search(r"\$schema(?:=|:\s*)(\S+)", comment, re.IGNORECASE)):
            return named.group(1)

    # A backslash may be part of an escaped spelling of the key
    if "$schema" not in content and "\\" not in content:
        return None
    try:
        url = query_first_document(content, '.["$schema"]')
    except YQError:
        return None
    return url if isinstance(url, str) else None


def extract_from_toml(content: str) -> str | None:
    """Extract schema URL from TOML content.

    Supports:
    - Taplo directive at the top: #:schema URL
    - Top-level $schema key
    """
    directive_match = re.search(r"#:schema\s+(\S+)", header_comments(content))
    if directive_match:
        return directive_match.group(1)

    try:
        url = tomlkit.parse(content).get("$schema")
    except (ParseError, TOMLKitError):
        return None
    return url if isinstance(url, str) else None


def extract_schema_url_from_content(file_path: Path) -> str | None:
    """Get the schema URL that a file names, or None if it names none."""
    if not file_path.exists():
        return None

    try:
        content = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return schema_url_in(content, file_path.name)


def schema_url_in(content: str, filename: str) -> str | None:
    """Get the schema URL that JSON, YAML, or TOML text names.

    It is the value of a top-level "$schema" key, or stands in a YAML comment.
    """
    # Path.suffix is empty for a dotfile such as ".jsonc"
    match filename.lower().rpartition(".")[2]:
        case "json" | "jsonc":
            return extract_from_json(content)
        case "yaml" | "yml":
            # YAML files might contain JSON, so fall back to JSON extraction
            return extract_from_yaml(content) or extract_from_json(content)
        case "toml":
            return extract_from_toml(content)
        case _:
            return None


def turns_schema_off(in_file: str | None) -> bool:
    """Tell whether a file names "none", which YAML editors take as no schema at all."""
    return in_file is not None and in_file.lower() == "none"


def match_in_any_folder(path: PurePath, pattern: str) -> bool:
    """Match a path against a glob that can start in any folder, as in a catalog."""
    start = pattern.replace("\\", "/").removeprefix("./").removeprefix("/")
    start = start.removeprefix("**/")
    # A pattern that is empty or ends in a slash names no file
    names_file = bool(start) and not start.endswith("/")
    return names_file and match_from_top(path, f"**/{start}")


def match_from_top(path: PurePath, pattern: str) -> bool:
    """Match a path in a project against a glob that starts in its top folder.

    A star stays within one folder, and ** stands for any number of folders. A glob
    that ends in a slash names a folder, so it matches no file.
    """
    glob = pattern.replace("\\", "/")
    if glob.endswith("/"):
        return False
    folders = glob.removeprefix("./").strip("/").split("/")
    # Not path.parts, where the drive of a Windows path ends in a backslash
    # From the end, because most globs already fail at the file's name
    names = path.as_posix().split("/")[::-1]
    # How many names the parts so far can stand for
    counts = {0}
    for folder in folders[::-1]:
        if folder == "**":
            counts = set(range(min(counts), len(names) + 1))
        else:
            counts = {
                count + 1
                for count in counts
                if count < len(names) and name_matches(names[count], folder)
            }
        if not counts:
            return False
    return len(names) in counts


def name_matches(name: str, pattern: str) -> bool:
    """Match the name of a file or folder. "!(a|b)" stands for anything but a or b."""
    start, negated, rest = pattern.partition("!(")
    if not negated:
        return fnmatch.fnmatch(name, pattern)
    excluded, _, end = rest.partition(")")
    return fnmatch.fnmatch(name, f"{start}*{end}") and not any(
        fnmatch.fnmatch(name, f"{start}{other}{end}") for other in excluded.split("|")
    )


def is_url(reference: str) -> bool:
    """Tell a URL from a path and from a name such as urn:acme:config."""
    return "://" in reference


def resolve_reference(reference: str, file_path: Path) -> str:
    """Turn a path to an existing schema into a file URL.

    Args:
        reference: URL or path. A path can have escapes such as %20.
        file_path: The file that names the schema. A relative path starts in its folder.

    Returns:
        A file URL if the path leads to a file, with the part of the schema that the
        reference names after "#". Otherwise the reference as it is.
    """
    if is_url(reference):
        return reference
    name, _, part = reference.partition("#")
    folder = file_path.resolve().parent
    for text in (unquote(name), name):
        # As in a URL, ".." takes away the folder before it, also if that is a link
        path = Path(os.path.normpath(folder / text))
        if file_exists(path):
            return path.as_uri() + (f"#{part}" if part else "")
    return reference


def normalize_schema_url(url: str) -> str:
    """Give the URLs that serve the same schema one form."""
    url = url.removesuffix("#")
    if url.startswith("http://"):
        url = f"https://{url.removeprefix('http://')}"
    for host in ("https://www.schemastore.org/", "https://json.schemastore.org/"):
        if url.startswith(host):
            return (
                f"https://json.schemastore.org/{url[len(host) :].removesuffix('.json')}"
            )
    return url


def local_path(uri: str) -> Path:
    """Get the path that a file URL or a plain path names."""
    if not uri.startswith("file://"):
        return Path(uri)
    # An empty part means the whole schema. Python before 3.14 takes it as the name's end
    text = uri.removeprefix("file://").removesuffix("#")
    # On Windows, the URL of a file in WSL or on a network drive starts with a host
    place = text if text.startswith("/") else f"//{text}"
    try:
        path = Path(url2pathname(place))
    except (OSError, ValueError):  # From Python 3.14, for file:////server/share
        path = Path(unquote(place))
    # A person can write a file URL without escapes
    return Path(text) if not file_exists(path) and file_exists(Path(text)) else path


def names_folder(pattern: str) -> bool:
    """Tell whether a file pattern spells out a folder, or only the file's name."""
    folders = pattern.replace("\\", "/").split("/")[:-1]
    return any(folder.strip("*?") for folder in folders)


def best_matches(
    file_path: Path,
    schemas: Iterable[tuple[SchemaInfo, list[str]]],
    fits: Callable[[Path, str], bool] = match_in_any_folder,
) -> list[SchemaInfo]:
    """Find the schemas whose patterns fit a file.

    Args:
        file_path: File to find schemas for.
        schemas: Each schema with its file patterns.
        fits: Whether a pattern fits the file.

    Returns:
        Each schema once. If the pattern of one also names the folder, those that fit
        only the file's name are left out.
    """
    by_folder: dict[str, SchemaInfo] = {}
    by_name: dict[str, SchemaInfo] = {}
    for schema, patterns in schemas:
        for pattern in patterns:
            if fits(file_path, pattern):
                found = by_folder if names_folder(pattern) else by_name
                found.setdefault(normalize_schema_url(schema.url), schema)
    return list((by_folder or by_name).values())


def words_of(text: str) -> list[str]:
    """Split a text into its words, in lower case."""
    return re.findall(r"[^\W_]+", text.lower())


def matching_words(words: list[str], text: str) -> list[int]:
    """Find which of the words a word of the text starts with.

    Spaces and punctuation in the text do not count: "argocd" matches "Argo CD".

    Returns:
        The positions in the list of the words that match.
    """
    parts = words_of(text)
    rest = ["".join(parts[start:]) for start in range(len(parts))]
    return [n for n, word in enumerate(words) if any(r.startswith(word) for r in rest)]


def search_entries(entries: Iterable[SchemaEntry], text: str) -> list[SchemaEntry]:
    """Find the schemas that match any word of a text.

    The URL is not searched: most name the site that hosts the schema. Nor are numbers
    in the text: the version in "openapi 3.1.0" fits the names of unrelated schemas.

    Returns:
        The schemas with the most words in their name first, then those with the most
        words anywhere, then those with the earliest word in their name: a tool comes
        before what it does, as in "github ci".
    """
    words = [w for w in dict.fromkeys(words_of(text)) if not w.isdigit()]
    ranked = []
    for entry in entries:
        everything = " ".join([entry.name, entry.description, *entry.fileMatch])
        matches = len(matching_words(words, everything))
        if matches:
            in_name = matching_words(words, entry.name)
            rank = (-len(in_name), -matches, in_name[:1], len(entry.name))
            ranked.append((rank, entry))
    return [entry for _, entry in sorted(ranked, key=itemgetter(0))]
