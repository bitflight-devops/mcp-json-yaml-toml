"""What the search for a schema reads: files, catalogs, addresses, and patterns."""

from __future__ import annotations

import fnmatch
import hashlib
import logging
import os
import re
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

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
    from strong_typing.core import Schema

logger = logging.getLogger(__name__)

# Files that hold no schema and can be large
RECORD_SUFFIXES = frozenset({".jsonl", ".ndjson"})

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


def exact_glob(path: PurePath) -> str:
    """Write the glob that matches only this path."""
    glob = re.sub(r"[*?[]", r"[\g<0>]", path.as_posix()).replace("!(", "![(]")
    # A glob has no way to write the backslash that a name can have outside Windows
    return glob.replace("\\", "?")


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


def schema_filename(url: str) -> str:
    """Get the filename a schema URL points to, always ending in .json."""
    try:
        path = urlsplit(url).path
    except ValueError:  # Such as http://[host]/
        path = url
    name = PurePosixPath(path).name or "schema"
    return name if name.endswith(".json") else f"{name}.json"


def editor_cache_filenames(url: str) -> tuple[str, str]:
    """Get the names that vscode-yaml and VS Code give their copy of a URL's schema.

    https://github.com/redhat-developer/vscode-yaml/blob/1.23.0/src/json-schema-cache.ts#L53-L58
    https://github.com/microsoft/vscode/blob/1.151.1/extensions/json-language-features/client/src/node/schemaCache.ts#L145-L147
    """
    encoded = url.encode()
    return (
        hashlib.md5(encoded, usedforsecurity=False).hexdigest(),
        f"{hashlib.sha256(encoded).hexdigest()}.schema.json",
    )


def declared_id(schema: Schema) -> str:
    """Get the URL or URN that a schema gives itself, but not a relative one."""
    schema_id = schema.get("$id", schema.get("id"))  # Draft 4 has no dollar sign
    return schema_id if isinstance(schema_id, str) and ":" in schema_id else ""


def find_copy(folder: Path, schema_url: str) -> tuple[Path, Schema] | None:
    """Find the file in a folder that holds the schema of a URL, and load it."""
    for name in editor_cache_filenames(schema_url):
        schema = try_load_local_schema(folder / name)
        if schema is not None:
            return folder / name, schema

    wanted = normalize_schema_url(schema_url)
    filename = schema_filename(schema_url)
    try:
        # Versions of a schema can share an $id, so the file named like the URL goes first
        entries = sorted(
            folder.iterdir(), key=lambda path: (path.name != filename, path.name)
        )
    except OSError:
        return None
    for entry in entries:
        try:
            if not entry.is_file() or entry.suffix in RECORD_SUFFIXES:
                continue
        except OSError:
            continue
        schema = try_load_local_schema(entry)
        if not schema:
            continue
        own_id = declared_id(schema)
        if own_id and normalize_schema_url(own_id) == wanted:
            return entry, schema
    return None


def names_folder(pattern: str) -> bool:
    """Tell whether a file pattern spells out a folder, or only the file's name."""
    folders = pattern.replace("\\", "/").split("/")[:-1]
    return any(folder.strip("*?") for folder in folders)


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
