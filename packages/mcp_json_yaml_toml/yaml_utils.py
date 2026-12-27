"""YAML loading and serialization shared by the tools.

Load YAML through this module. A plain ruamel.yaml safe loader rejects files with
application tags, such as ``!Ref`` in CloudFormation or ``!reference`` in GitLab CI.
"""

from __future__ import annotations

import datetime
from io import StringIO
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.constructor import SafeConstructor
from ruamel.yaml.nodes import MappingNode, ScalarNode, SequenceNode
from ruamel.yaml.representer import SafeRepresenter

_LOCAL_TIME_TAG = "!toml-local-time"


class _TagTolerantConstructor(SafeConstructor):
    """Constructor that reads a value with an unknown tag as if it had no tag."""


def _construct_untagged(constructor: SafeConstructor, node: Any) -> Any:
    """Construct a node's value and ignore its tag, as yq does for JSON output."""
    if isinstance(node, MappingNode):
        return constructor.construct_mapping(node, deep=True)
    if isinstance(node, SequenceNode):
        return constructor.construct_sequence(node, deep=True)
    is_plain = node.style is None
    tag = constructor.resolver.resolve(ScalarNode, node.value, (is_plain, not is_plain))
    untagged = ScalarNode(
        tag, node.value, node.start_mark, node.end_mark, style=node.style
    )
    return constructor.construct_object(untagged)


_TagTolerantConstructor.add_constructor(None, _construct_untagged)
_TagTolerantConstructor.add_constructor("tag:yaml.org,2002:binary", _construct_untagged)
_TagTolerantConstructor.add_constructor(
    _LOCAL_TIME_TAG, lambda _constructor, node: datetime.time.fromisoformat(node.value)
)


class _TypedRepresenter(SafeRepresenter):
    """YAML representer that also accepts TOML's local times, as strings."""

    def ignore_aliases(self, data: Any) -> bool:
        """Write repeated values in full, not as generated anchors."""
        return True


def _represent_datetime(
    representer: SafeRepresenter, value: datetime.datetime
) -> ScalarNode:
    """Write a date and time in RFC 3339 form, which JSON and TOML also use."""
    text = value.isoformat().replace("+00:00", "Z")
    return representer.represent_scalar("tag:yaml.org,2002:timestamp", text)


def _represent_text(representer: SafeRepresenter, value: str) -> ScalarNode:
    """Write text with several lines as a block, if a block can hold it exactly."""
    lines = value.split("\n")
    fits_block = len(lines) > 1 and all(
        line.isprintable() and line == line.rstrip() for line in lines
    )
    starts_with_text = bool(value[:1].strip())
    style = "|" if fits_block and starts_with_text else None
    return representer.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_TypedRepresenter.add_representer(datetime.datetime, _represent_datetime)
_TypedRepresenter.add_representer(str, _represent_text)
_TypedRepresenter.add_representer(
    datetime.time,
    lambda representer, value: representer.represent_str(value.isoformat()),
)


class _TaggedTimeRepresenter(_TypedRepresenter):
    """YAML representer that marks TOML's local times with a tag."""


_TaggedTimeRepresenter.add_representer(
    datetime.time,
    lambda representer, value: representer.represent_scalar(
        _LOCAL_TIME_TAG, value.isoformat()
    ),
)


def dump_yaml(data: Any, *, tag_times: bool = False) -> str:
    """Serialize data to YAML, keeping dates and floats typed.

    Args:
        data: Data to serialize.
        tag_times: Mark local times with a tag that ``load_yaml_documents`` reads
            back as times. YAML has no such type, so they are strings otherwise.

    Returns:
        The YAML text.
    """
    yaml = YAML(typ="safe", pure=True)
    yaml.Representer = _TaggedTimeRepresenter if tag_times else _TypedRepresenter
    yaml.default_flow_style = False
    yaml.sort_base_mapping_type_on_output = False
    stream = StringIO()
    yaml.dump(data, stream)
    return stream.getvalue()


def load_yaml_documents(text: str) -> list[Any]:
    """Load every document in YAML text as plain Python data.

    Raises:
        YAMLError: If the text is not valid YAML.
    """
    yaml = YAML(typ="safe", pure=True)
    yaml.Constructor = _TagTolerantConstructor
    return list(yaml.load_all(text))


__all__ = ["dump_yaml", "load_yaml_documents"]
