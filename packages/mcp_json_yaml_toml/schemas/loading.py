"""What the search for a schema reads: files, catalogs, addresses, and patterns."""

from __future__ import annotations

import fnmatch
import logging
import os
import re
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from strong_typing.exception import JsonKeyError, JsonTypeError, JsonValueError
from strong_typing.serialization import json_to_object

from mcp_json_yaml_toml.json_text import load_json_with_comments
from mcp_json_yaml_toml.schemas.config_file import file_exists
from mcp_json_yaml_toml.schemas.models import SchemaCatalog

if TYPE_CHECKING:
    from strong_typing.core import Schema

logger = logging.getLogger(__name__)

# Names that many unrelated schemas use, so a match on the name alone proves nothing
GENERIC_SCHEMA_NAMES = frozenset({"schema", "schema.json"})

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
    """Write the glob of a path, which matches no other path that has no backslash."""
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


def one_spelling(address: str) -> str:
    """Write a web address so that two ways to write the same one are equal.

    Only the scheme and the host are the same in capital letters. A path is not.
    """
    address = re.sub(r"^[^:/?#]+://[^/?#]*", lambda at: at[0].lower(), address)
    address = address.removesuffix("#")
    if address.startswith("http://"):
        return f"https://{address.removeprefix('http://')}"
    return address


def normalize_schema_url(url: str) -> str:
    """Give the URLs that serve the same schema one form."""
    url = one_spelling(url)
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


def schema_filename(url: str) -> str:
    """Get the filename a schema URL points to, always ending in .json."""
    try:
        path = urlsplit(url).path
    except ValueError:  # Such as http://[host]/
        path = url
    name = PurePosixPath(path).name or "schema"
    return name if name.endswith(".json") else f"{name}.json"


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
