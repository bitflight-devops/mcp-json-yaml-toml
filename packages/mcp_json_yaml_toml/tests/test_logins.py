"""Logins from .netrc, with a web on this computer that sees who gets which login."""

from __future__ import annotations

import json
from base64 import b64decode, b64encode
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest
import trustme

from mcp_json_yaml_toml.backends import binary_manager
from mcp_json_yaml_toml.backends.base import YQError
from mcp_json_yaml_toml.backends.binary_manager import DEFAULT_YQ_VERSION
from mcp_json_yaml_toml.check import check_files
from mcp_json_yaml_toml.runtime import schema_manager
from mcp_json_yaml_toml.schemas.manager import SchemaManager
from mcp_json_yaml_toml.schemas.models import UnusableSchemaError
from mcp_json_yaml_toml.schemas.refresh import refresh_saved

if TYPE_CHECKING:
    from collections.abc import Callable
    from http.server import BaseHTTPRequestHandler
    from pathlib import Path

pytestmark = pytest.mark.integration

SCHEMA = {"properties": {"port": {"type": "string"}}}

# The only login that each host accepts
LOGIN = "reader:s3cret"

NETRC = "machine good.example login reader password s3cret\n"
EXPIRED = "machine good.example login reader password 0ld\n"
OTHER = "machine other.example login reader password 0ther\n"
PRIVATE = "https://good.example/401/app.json"
ELSEWHERE = "https://evil.example/401/app.json"


@dataclass
class Web:
    """Each address that was asked for, with the login that came with the request.

    ``/403/app.json`` answers HTTP 403 to a request without a login. What follows a
    question mark is where an address redirects to. The body of a refusal or a redirect
    never comes if the web holds it back.
    """

    asked: list[tuple[str, str]] = field(default_factory=list)
    holds_back: bool = False

    def answer(self, request: BaseHTTPRequestHandler) -> None:
        header = request.headers["Authorization"] or ""
        login = b64decode(header.removeprefix("Basic ")).decode()
        address = request.path
        if address.startswith("/"):
            address = f"https://{request.headers['Host']}{address}"
        self.asked.append((address, login))
        place = urlsplit(address)
        refusal = place.path.split("/")[1]
        body = b""
        if login not in {"", LOGIN}:
            request.send_response(401)
        elif refusal.isdecimal() and not login:
            request.send_response(int(refusal))
        elif place.query:
            request.send_response(302)
            request.send_header("Location", place.query)
        else:
            request.send_response(200)
            is_catalog = place.path.endswith("/catalog.json")
            body = json.dumps({"schemas": []} if is_catalog else SCHEMA).encode()
        if self.holds_back and not body:
            request.send_header("Content-Length", "1")
            request.end_headers()
            request.wfile.flush()
            request.rfile.read(1)  # Until the client hangs up
            return
        request.send_header("Content-Length", str(len(body)))
        request.end_headers()
        request.wfile.write(body)


@pytest.fixture
def web(
    start_web: Callable[..., None], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Web:
    web, ca = Web(), trustme.CA()
    ca.cert_pem.write_to_path(tmp_path / "ca.pem")
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    start_web(web.answer, ca.issue_cert)
    return web


@pytest.fixture
def netrc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Name the file with the logins, which a test has to write."""
    file = tmp_path / "logins"
    monkeypatch.setenv("NETRC", str(file))
    return file


@pytest.fixture
def manager(tmp_path: Path) -> SchemaManager:
    return SchemaManager(tmp_path / "cache")


def why_not(manager: SchemaManager, url: str) -> str:
    """Get what a person is told about an address that cannot be used."""
    with pytest.raises(UnusableSchemaError) as refused:
        manager.fetch_schema(url)
    return str(refused.value).removesuffix(
        " (the next try is a minute after a failed one)"
    )


@pytest.mark.parametrize("status", [401, 403, 404])
def test_schema_when_its_host_refuses_then_the_login_for_the_host_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, status: int
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = f"https://good.example/{status}/app.json"

    assert manager.fetch_schema(url) == SCHEMA
    assert web.asked == [(url, ""), (url, LOGIN)]


@pytest.mark.parametrize("text", [EXPIRED, "machine good.example password a b\n"])
def test_schema_when_everybody_can_read_it_then_a_bad_login_changes_nothing(
    web: Web, netrc: Path, manager: SchemaManager, text: str
) -> None:
    netrc.write_text(text, "utf-8")
    url = "https://good.example/app.json"

    assert manager.fetch_schema(url) == SCHEMA
    assert web.asked == [(url, "")]


def test_schema_when_the_login_has_expired_then_the_message_names_it(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    netrc.write_text(EXPIRED, "utf-8")

    assert why_not(manager, PRIVATE) == (
        "the server answered HTTP 401 to a request with the login for good.example "
        f"from {netrc}"
    )
    assert web.asked == [(PRIVATE, ""), (PRIVATE, "reader:0ld")]


@pytest.mark.parametrize("host", ["evil.example", "default"])
@pytest.mark.parametrize(
    "more",
    [
        "",
        "default login reader password s3cret\n",
        "machine evil.example\ndefault login reader password s3cret\n",
        "machine evil.example\nmachine\nlogin reader password s3cret\n",
        "macdef init\nmachine evil.example login reader password s3cret\n",
        "machine x # was machine evil.example\nlogin reader password s3cret\n",
    ],
)
def test_schema_when_the_file_does_not_name_the_host_then_no_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, host: str, more: str
) -> None:
    netrc.write_text(NETRC + more, "utf-8")
    url = f"https://{host}/401/app.json"

    assert why_not(manager, url) == (
        f"the server answered HTTP 401, and there is no login for {host} in {netrc}"
    )
    assert web.asked == [(url, "")]


@pytest.mark.parametrize(
    "entry",
    [
        "login ann password a\n#machine good.example\nlogin b password c",
        "login ann password a\nmachne good.example\nlogin b password c",
        "login ann\n#machine good.example\npassword c login b",
        "password a\n#default\nlogin b password c",
        pytest.param("password a\nlogin b\npassword c", id="two lines swapped"),
    ],
)
def test_schema_when_an_entry_has_a_second_login_then_none_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, entry: str
) -> None:
    """The line that is missing between them is the one with the name of another host."""
    netrc.write_text(f"machine evil.example {entry}", "utf-8")

    assert why_not(manager, ELSEWHERE) == (
        f"the server answered HTTP 401, and {netrc}, which can have a login for "
        "evil.example, has a second login or password in the entry for it"
    )
    assert web.asked == [(ELSEWHERE, "")]


def test_schema_when_there_is_no_file_then_the_message_names_the_missing_login(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    assert why_not(manager, PRIVATE) == (
        "the server answered HTTP 401, and there is no login for good.example in "
        f"{netrc}"
    )
    assert web.asked == [(PRIVATE, "")]


@pytest.mark.parametrize("scheme", ["https", "http"])
def test_schema_when_it_is_missing_then_the_message_speaks_of_no_login(
    web: Web, netrc: Path, manager: SchemaManager, scheme: str
) -> None:
    url = f"{scheme}://evil.example/404/app.json"

    assert why_not(manager, url) == "the server answered HTTP 404"
    assert web.asked == [(url, "")]


@pytest.mark.parametrize("before", ["", "https://good.example/401/to?"])
def test_schema_when_the_connection_is_not_encrypted_then_no_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, before: str
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = PRIVATE.replace("https", "http")

    assert why_not(manager, before + url) == (
        f"the server answered HTTP 401, and a login from {netrc} is sent only to https "
        "addresses"
    )
    assert web.asked[-1] == (url, "")


def test_schema_when_its_host_redirects_to_another_then_the_login_stays_behind(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = f"https://good.example/401/to?{ELSEWHERE}"

    assert why_not(manager, url) == (
        "the server answered HTTP 401, and there is no login for evil.example in "
        f"{netrc}"
    )
    assert web.asked == [(url, ""), (url, LOGIN), (ELSEWHERE, "")]


@pytest.mark.parametrize("start", ["https://evil.example", "http://good.example"])
def test_schema_when_another_address_redirects_to_it_then_only_its_host_gets_the_login(
    web: Web, netrc: Path, manager: SchemaManager, start: str
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = f"{start}/to?{PRIVATE}"

    assert manager.fetch_schema(url) == SCHEMA
    assert web.asked == [(url, ""), (PRIVATE, ""), (PRIVATE, LOGIN)]


def test_schema_when_its_address_holds_a_login_then_the_file_does_not_count(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = PRIVATE.replace("good", "me:mine@good")

    assert why_not(manager, url) == (
        "the server answered HTTP 401 to the login in the address"
    )
    assert web.asked == [(PRIVATE, "me:mine")]


@pytest.mark.parametrize(
    "start", ["good.example:", "good.example\\", "good.example%2f"]
)
def test_schema_when_its_address_only_looks_like_the_host_then_no_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, start: str
) -> None:
    netrc.write_text(NETRC, "utf-8")

    message = why_not(manager, f"https://{start}@evil.example/401/app.json")

    assert message == "the server answered HTTP 401 to the login in the address"
    [(asked, sent)] = web.asked
    assert asked == ELSEWHERE
    assert sent.startswith("good.example")


def test_schema_when_a_redirect_only_looks_like_the_host_then_no_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = "https://evil.example/to?https://good.example:@evil.example/401/app.json"

    assert why_not(manager, url) == (
        "the server answered HTTP 401, and there is no login for evil.example in "
        f"{netrc}"
    )
    assert web.asked == [(url, ""), (ELSEWHERE, "")]


@pytest.mark.parametrize(
    ("host", "name"),
    [
        ("good.example", "GOOD.Example"),
        ("good.example:8443", "good.example"),
        ("m\u00fcnchen.example", "xn--mnchen-3ya.example"),
    ],
)
def test_schema_when_the_file_writes_the_host_in_another_way_then_its_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, host: str, name: str
) -> None:
    netrc.write_text(NETRC.replace("good.example", name), "utf-8")

    assert manager.fetch_schema(f"https://{host}/401/app.json") == SCHEMA
    assert web.asked[-1][1] == LOGIN


@pytest.mark.parametrize(
    "url", [PRIVATE, "https://good.example/app.json?https://good.example/401/app.json"]
)
def test_schema_when_the_body_of_a_refusal_never_comes_then_the_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, url: str
) -> None:
    netrc.write_text(NETRC, "utf-8")
    web.holds_back = True

    assert manager.fetch_schema(url) == SCHEMA


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(f"# one of two\n\n# at work\n{NETRC}", id="comments"),
        pytest.param(f"#{EXPIRED}{NETRC}", id="entry in a comment"),
        pytest.param(f"{NETRC[:-1]} # password 0ld", id="comment behind the password"),
        pytest.param(
            NETRC.replace(" password", " # login of the bot\npassword"),
            id="comment behind the name",
        ),
        pytest.param(f"{OTHER[:-1]} # no login\n{NETRC}", id="comment before an entry"),
        pytest.param(f"macdef init\n{EXPIRED}\n{NETRC}", id="macro"),
        pytest.param(f"macdef init\n{EXPIRED} \t\n{NETRC}", id="macro before spaces"),
        pytest.param(f"{NETRC}macdef init\n{EXPIRED}", id="macro at the end"),
        pytest.param(NETRC.replace("login", "port 443 login"), id="unknown word"),
        pytest.param(NETRC.replace("login", "account login login"), id="account"),
        pytest.param(
            NETRC.replace(" login", "\n\n  login").replace(" pass", "\n\tpass"),
            id="a line for each part",
        ),
        pytest.param(
            f"machine x login a password \n{NETRC}", id="empty password before"
        ),
        pytest.param(NETRC.replace("machine", "MACHINE"), id="capitals"),
        pytest.param(f"{NETRC}{EXPIRED}", id="two entries"),
        pytest.param(f"machine good.example\n{NETRC}", id="empty entry"),
        pytest.param(f"default login a password b\n{NETRC}", id="default first"),
        pytest.param(f"\ufeff{NETRC}", id="mark of the encoding"),
    ],
)
def test_schema_when_the_file_has_more_than_the_login_then_the_login_is_sent(
    web: Web, netrc: Path, manager: SchemaManager, text: str
) -> None:
    netrc.write_text(text, "utf-8")

    assert manager.fetch_schema(PRIVATE) == SCHEMA


@pytest.mark.parametrize(
    ("entry", "login"),
    [
        ('login ann password "my s3cret"', "ann:my s3cret"),
        (r'login ann password "a\\b\"c"', r'ann:a\b"c'),
        (r"login ann password a\1", r"ann:a\1"),
        ('login ann password a"b', 'ann:a"b'),
        ("login ann password #a", "ann:#a"),
        ("login ann password a\u00a0b", "ann:a\u00a0b"),
        ("login t0ken", "t0ken:"),
        ("password t0ken", ":t0ken"),
        # Without its second quotation mark, it does not take the next entry with it
        (f'login ann password "a\n{OTHER}machine x password "b"', 'ann:"a'),
    ],
)
def test_schema_when_a_login_is_unusual_then_it_is_sent_as_written(
    web: Web, netrc: Path, manager: SchemaManager, entry: str, login: str
) -> None:
    netrc.write_text(f"machine good.example {entry}", "utf-8")

    why_not(manager, PRIVATE)

    assert web.asked[-1] == (PRIVATE, login)


@pytest.mark.parametrize("status", [401, 404])
@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (NETRC.encode("utf-16"), "is not in UTF-8"),
        (None, "cannot be read (Is a directory)"),
    ],
)
def test_schema_when_the_file_cannot_be_read_then_the_message_quotes_none_of_it(
    web: Web,
    netrc: Path,
    manager: SchemaManager,
    content: bytes | None,
    problem: str,
    status: int,
) -> None:
    if content is None:
        netrc.mkdir()
    else:
        netrc.write_bytes(content)
    url = f"https://good.example/{status}/app.json"

    assert why_not(manager, url) == (
        f"the server answered HTTP {status}, and {netrc}, which can have a login for "
        f"good.example, {problem}"
    )
    assert web.asked == [(url, "")]


def test_schema_when_a_login_was_sent_then_no_message_log_or_saved_file_has_it(
    web: Web, netrc: Path, manager: SchemaManager, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(1)
    netrc.write_text(NETRC + EXPIRED.replace("good", "old"), "utf-8")

    manager.fetch_schema(PRIVATE)
    message = why_not(manager, PRIVATE.replace("good", "old"))

    sent = {login for _, login in web.asked if login}
    assert sent == {LOGIN, "reader:0ld"}
    saved = [file for file in manager.cache_dir.rglob("*") if file.is_file()]
    assert saved
    told = [message, caplog.text, *(file.read_text("utf-8") for file in saved)]
    for login in sent:
        for secret in (login.partition(":")[2], b64encode(login.encode()).decode()):
            assert not [text for text in told if secret in text]


def test_schema_when_a_login_is_added_later_then_it_counts_without_a_restart(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    why_not(manager, PRIVATE)
    netrc.write_text(NETRC, "utf-8")

    assert manager.fetch_schema("https://good.example/401/other.json") == SCHEMA


def test_catalog_when_its_host_refuses_then_the_login_for_the_host_is_sent(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    netrc.write_text(NETRC, "utf-8")
    url = "https://good.example/401/catalog.json"

    assert manager.load_catalog(url) is not None
    assert web.asked == [(url, ""), (url, LOGIN)]


def test_refresh_when_a_host_refuses_then_the_login_for_the_host_is_sent(
    web: Web, netrc: Path, manager: SchemaManager
) -> None:
    netrc.write_text(NETRC, "utf-8")
    manager.fetch_schema(PRIVATE)
    web.asked.clear()

    [answer] = refresh_saved(manager)

    assert answer.result == "unchanged"
    assert web.asked == [(PRIVATE, ""), (PRIVATE, LOGIN)]


def test_check_when_a_schema_links_to_a_private_one_then_the_login_opens_it(
    web: Web,
    netrc: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(schema_manager, "cache_dir", tmp_path / "cache")
    netrc.write_text(NETRC, "utf-8")
    (tmp_path / "schema.json").write_text(json.dumps({"$ref": PRIVATE}), "utf-8")
    file = tmp_path / "app.json"
    file.write_text('{"$schema": "./schema.json", "port": 1}', "utf-8")

    assert check_files([str(file)]) == 1
    assert "$.port: 1 is not of type 'string'" in capsys.readouterr().out
    assert web.asked[-1] == (PRIVATE, LOGIN)


@pytest.mark.parametrize("version", [DEFAULT_YQ_VERSION, "v0.0.1"])
def test_yq_when_github_refuses_its_download_then_no_login_is_sent(
    web: Web, netrc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    """The checksums of the second version have to be downloaded first."""
    netrc.write_text(NETRC.replace("good.example", "github.com"), "utf-8")
    for token in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(token, raising=False)
    monkeypatch.setattr(binary_manager, "GITHUB_REPO", "401/yq")

    with pytest.raises(YQError, match="HTTP 401"):
        binary_manager.download_release("yq_linux_amd64", version, [tmp_path / "yq"])

    assert [login for _, login in web.asked] == [""]


@pytest.fixture
def home_with_logins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Make a home folder that no variable but those of the system names."""
    home = tmp_path / "home"
    home.mkdir()
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(home))
    monkeypatch.delenv("NETRC", raising=False)
    return home


@pytest.mark.e2e
@pytest.mark.parametrize(
    "files",
    [{".netrc": NETRC}, {"_netrc": NETRC}, {".netrc": NETRC, "_netrc": EXPIRED}],
)
def test_login_when_no_variable_names_the_file_then_the_one_at_home_counts(
    web: Web, home_with_logins: Path, manager: SchemaManager, files: dict[str, str]
) -> None:
    for name, text in files.items():
        (home_with_logins / name).write_text(text, "utf-8")

    assert manager.fetch_schema(PRIVATE) == SCHEMA


def test_login_when_the_variable_is_empty_then_the_file_at_home_counts(
    web: Web,
    home_with_logins: Path,
    manager: SchemaManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (home_with_logins / ".netrc").write_text(NETRC, "utf-8")
    monkeypatch.setenv("NETRC", "")

    assert manager.fetch_schema(PRIVATE) == SCHEMA


@pytest.mark.e2e
def test_login_when_the_variable_starts_with_a_tilde_then_it_names_a_file_at_home(
    web: Web,
    home_with_logins: Path,
    manager: SchemaManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (home_with_logins / ".netrc").write_text(EXPIRED, "utf-8")
    (home_with_logins / "logins").write_text(NETRC, "utf-8")
    monkeypatch.setenv("NETRC", "~/logins")

    assert manager.fetch_schema(PRIVATE) == SCHEMA


@pytest.mark.e2e
def test_login_when_others_can_read_the_file_then_it_counts(
    web: Web, home_with_logins: Path, manager: SchemaManager
) -> None:
    """Git takes such a file too, and a CI job mostly writes one."""
    file = home_with_logins / ".netrc"
    file.write_text(NETRC, "utf-8")
    file.chmod(0o644)

    assert manager.fetch_schema(PRIVATE) == SCHEMA


def test_login_when_the_home_folder_cannot_be_read_then_the_message_says_so(
    web: Web,
    home_with_logins: Path,
    manager: SchemaManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(home_with_logins / ("x" * 300)))

    assert "HTTP 401" in why_not(manager, PRIVATE)
    assert "cannot be read (File name too long)" in why_not(manager, ELSEWHERE)


def test_schema_when_the_variable_names_an_unknown_user_then_there_is_no_login(
    web: Web, manager: SchemaManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NETRC", "~nobody-has-this-name/logins")

    assert "there is no login for good.example in ~nobody" in why_not(manager, PRIVATE)
