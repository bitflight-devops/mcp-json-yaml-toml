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
_TagTolerantConstructor.add_constructor(
    _LOCAL_TIME_TAG, lambda _constructor, node: datetime.time.fromisoformat(node.value)
)


class _TypedRepresenter(SafeRepresenter):
    """YAML representer that also accepts TOML's local times, as strings."""


_TypedRepresenter.add_representer(
    datetime.time,
    lambda representer, value: representer.represent_str(value.isoformat()),
)


class _TaggedTimeRepresenter(SafeRepresenter):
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
