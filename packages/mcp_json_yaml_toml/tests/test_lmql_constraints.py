"""Tests for LMQL constraint validation."""

from __future__ import annotations

import pytest

from mcp_json_yaml_toml.lmql_constraints import (
    ConfigFormatConstraint,
    ConstraintRegistry,
    FilePathConstraint,
    IntConstraint,
    JSONValueConstraint,
    KeyPathConstraint,
    ValidationResult,
    YQExpressionConstraint,
    YQPathConstraint,
    create_enum_constraint,
    get_constraint_hint,
    validate_tool_input,
)


class TestValidationResult:
    """Tests for ValidationResult dataclass."""

    def test_validation_result_when_valid_then_no_error(self) -> None:
        result = ValidationResult(valid=True)
        assert result.valid is True
        assert result.error is None
        assert result.is_partial is False

    def test_validation_result_when_minimal_then_dict_minimal(self) -> None:
        result = ValidationResult(valid=True)
        d = result.to_dict()
        assert d == {"valid": True}

    def test_validation_result_when_full_then_dict_complete(self) -> None:
        result = ValidationResult(
            valid=False,
            error="test error",
            is_partial=True,
            remaining_pattern=".*",
            suggestions=["a", "b"],
        )
        d = result.to_dict()
        assert d["valid"] is False
        assert d["error"] == "test error"
        assert d["is_partial"] is True
        assert d["remaining_pattern"] == ".*"
        assert d["suggestions"] == ["a", "b"]


class TestYQPathConstraint:
    """Tests for YQ_PATH constraint."""

    @pytest.mark.parametrize(
        "path",
        [".name", ".users.name", ".users[0]", ".users[*]", ".data.users[0].name"],
    )
    def test_yq_path_when_valid_then_accepts(self, path: str) -> None:
        result = YQPathConstraint.validate(path)
        assert result.valid is True

    def test_yq_path_when_empty_then_partial(self) -> None:
        result = YQPathConstraint.validate("")
        assert result.valid is False
        assert result.is_partial is True

    def test_yq_path_when_missing_dot_then_suggests(self) -> None:
        result = YQPathConstraint.validate("users")
        assert result.valid is False
        assert ".users" in result.suggestions

    def test_yq_path_when_partial_then_evaluates(self) -> None:
        # .us is actually valid (a complete path)
        result = YQPathConstraint.validate(".us")
        assert result.valid is True

        # A truly partial path would be just "." - incomplete identifier
        result = YQPathConstraint.validate(".")
        assert result.valid is False
        assert result.is_partial is True


class TestYQExpressionConstraint:
    """Tests for YQ_EXPRESSION constraint."""

    @pytest.mark.parametrize(
        "expression", [".name", ".items | length", ".users | map(name)"]
    )
    def test_yq_expression_when_valid_then_accepts(self, expression: str) -> None:
        result = YQExpressionConstraint.validate(expression)
        assert result.valid is True

    def test_yq_expression_when_empty_then_partial(self) -> None:
        result = YQExpressionConstraint.validate("")
        assert result.valid is False
        assert result.is_partial is True

    def test_yq_expression_when_missing_dot_then_rejects(self) -> None:
        """
        Verify that YQExpressionConstraint rejects expressions missing a leading dot.

        Calls YQExpressionConstraint.validate with "items | length" and asserts the validation result is invalid.
        """
        result = YQExpressionConstraint.validate("items | length")
        assert result.valid is False


class TestConfigFormatConstraint:
    """Tests for CONFIG_FORMAT constraint."""

    @pytest.mark.parametrize("fmt", ["json", "yaml", "toml", "JSON"])
    def test_config_format_when_valid_then_accepts(self, fmt: str) -> None:
        result = ConfigFormatConstraint.validate(fmt)
        assert result.valid is True

    def test_config_format_when_invalid_then_suggests(self) -> None:
        result = ConfigFormatConstraint.validate("csv")
        assert result.valid is False
        assert "json" in result.suggestions

    def test_config_format_when_partial_match_then_suggests(self) -> None:
        result = ConfigFormatConstraint.validate("js")
        assert result.valid is False
        assert result.is_partial is True
        assert "json" in result.suggestions

    def test_config_format_when_empty_then_partial(self) -> None:
        result = ConfigFormatConstraint.validate("")
        assert result.valid is False
        assert result.is_partial is True


class TestIntConstraint:
    """Tests for INT constraint."""

    @pytest.mark.parametrize("value", ["42", "0", "-123", " 42"])
    def test_int_constraint_when_valid_then_accepts(self, value: str) -> None:
        result = IntConstraint.validate(value)
        assert result.valid is True

    @pytest.mark.parametrize("value", ["3.14", "abc"])
    def test_int_constraint_when_invalid_then_rejects(self, value: str) -> None:
        result = IntConstraint.validate(value)
        assert result.valid is False

    def test_int_constraint_when_letters_mixed_then_reports_invalid_char(self) -> None:
        result = IntConstraint.validate("12a")
        assert result.valid is False
        assert result.error is not None
        assert "Invalid character" in result.error

    def test_int_constraint_when_empty_then_partial(self) -> None:
        result = IntConstraint.validate("")
        assert result.valid is False
        assert result.is_partial is True

    def test_int_constraint_when_lone_minus_then_partial(self) -> None:
        """Lone minus sign is incomplete, not invalid."""
        result = IntConstraint.validate("-")
        assert result.valid is False
        assert result.is_partial is True
        assert result.error is None


class TestKeyPathConstraint:
    """Tests for KEY_PATH constraint."""

    @pytest.mark.parametrize(
        "key_path",
        [
            "name",
            ".name",
            "users.0.name",
            "users[0].name",
            ".users.[-1]",
            ".[0]",
            "my-key.$ref",
            "'my key'",
            'files["a*.txt"]."b\\u00e9\\"c"',
            'packages[""].version',
            '"\\ud83d\\ude00"',
        ],
    )
    def test_key_path_when_valid_then_accepts(self, key_path: str) -> None:
        assert KeyPathConstraint.validate(key_path).to_dict() == {"valid": True}

    @pytest.mark.parametrize(
        "key_path",
        [
            "",
            ".",
            "users.",
            "users[",
            "users[-",
            "users[0",
            'files["a.txt',
            "'a",
            '"\\u00',
        ],
    )
    def test_key_path_when_unfinished_then_partial(self, key_path: str) -> None:
        result = KeyPathConstraint.validate(key_path)
        assert result.valid is False
        assert result.is_partial is True

    @pytest.mark.parametrize(
        "key_path",
        [
            "a..b",
            "a b",
            "a | b",
            ".a[]",
            "a[*]",
            "a*",
            "a[b]",
            "a[0]b",
            "a[1:2]",
            '"a"b',
            '"\\x"',
            '"a\nb"',
            "length(a)",
            '"\\ud800"',
        ],
    )
    def test_key_path_when_invalid_then_refuses(self, key_path: str) -> None:
        result = KeyPathConstraint.validate(key_path)
        assert result.valid is False
        assert result.is_partial is False

    def test_key_path_when_suggesting_then_suggestions_and_examples_are_valid(
        self,
    ) -> None:
        suggestions = KeyPathConstraint.validate("a | b").suggestions
        examples = KeyPathConstraint.get_definition()["examples"]

        assert isinstance(examples, list)
        for key_path in [*suggestions, *examples]:
            assert KeyPathConstraint.validate(key_path).valid is True


class TestJSONValueConstraint:
    """Tests for JSON_VALUE constraint."""

    @pytest.mark.parametrize(
        "value", ['"hello"', "42", "true", "null", '["a", "b"]', '{"key": "value"}']
    )
    def test_json_value_when_valid_then_accepts(self, value: str) -> None:
        result = JSONValueConstraint.validate(value)
        assert result.valid is True

    @pytest.mark.parametrize("value", ["NaN", "[1e400]", "1" * 5000, r'"\ud800"'])
    def test_json_value_when_server_cannot_read_it_then_rejects(
        self, value: str
    ) -> None:
        result = JSONValueConstraint.validate(value)
        assert result.valid is False
        assert result.is_partial is False

    def test_json_value_when_incomplete_string_then_partial(self) -> None:
        result = JSONValueConstraint.validate('"hello')
        assert result.valid is False
        assert result.is_partial is True
        assert result.error is not None
        assert "Incomplete string" in result.error

    def test_json_value_when_incomplete_array_then_partial(self) -> None:
        result = JSONValueConstraint.validate('["a", "b"')
        assert result.valid is False
        assert result.is_partial is True
        assert result.error is not None
        assert "Incomplete array" in result.error

    def test_json_value_when_incomplete_object_then_partial(self) -> None:
        result = JSONValueConstraint.validate('{"key": "value"')
        assert result.valid is False
        assert result.is_partial is True
        assert result.error is not None
        assert "Incomplete object" in result.error

    def test_json_value_when_empty_then_partial(self) -> None:
        result = JSONValueConstraint.validate("")
        assert result.valid is False
        assert result.is_partial is True


class TestFilePathConstraint:
    """Tests for FILE_PATH constraint."""

    @pytest.mark.parametrize(
        "path",
        [
            "config.json",
            "./data/settings.yaml",
            "~/configs/app.toml",
            "/etc/config.json",
        ],
    )
    def test_file_path_when_valid_then_accepts(self, path: str) -> None:
        result = FilePathConstraint.validate(path)
        assert result.valid is True

    def test_file_path_when_empty_then_rejects(self) -> None:
        result = FilePathConstraint.validate("")
        assert result.valid is False

    def test_file_path_when_invalid_chars_then_rejects(self) -> None:
        result = FilePathConstraint.validate("config<test>.json")
        assert result.valid is False
        assert result.error is not None
        assert "Invalid characters" in result.error

    def test_file_path_when_null_byte_then_rejects(self) -> None:
        result = FilePathConstraint.validate("config\x00.json")
        assert result.valid is False
        assert result.error is not None
        assert "Null bytes" in result.error


class TestConstraintRegistry:
    """Tests for ConstraintRegistry."""

    def test_registry_when_known_constraint_then_returns(self) -> None:
        constraint = ConstraintRegistry.get("YQ_PATH")
        assert constraint is YQPathConstraint

    def test_registry_when_unknown_constraint_then_returns_none(self) -> None:
        constraint = ConstraintRegistry.get("UNKNOWN")
        assert constraint is None

    def test_registry_when_validate_known_then_validates(self) -> None:
        result = ConstraintRegistry.validate("YQ_PATH", ".name")
        assert result.valid is True

    def test_registry_when_validate_unknown_then_errors(self) -> None:
        result = ConstraintRegistry.validate("UNKNOWN", "value")
        assert result.valid is False
        assert result.error is not None
        assert "Unknown constraint" in result.error

    def test_registry_when_list_then_includes_expected(self) -> None:
        constraints = ConstraintRegistry.list_constraints()
        assert "YQ_PATH" in constraints
        assert "CONFIG_FORMAT" in constraints
        assert "INT" in constraints

    def test_registry_when_get_all_definitions_then_complete(self) -> None:
        definitions = ConstraintRegistry.get_all_definitions()
        assert "YQ_PATH" in definitions
        assert "name" in definitions["YQ_PATH"]


class TestDynamicConstraints:
    """Tests for dynamically created constraints."""

    def test_create_enum_constraint_when_valid_then_validates(self) -> None:
        StatusConstraint = create_enum_constraint(
            "STATUS", ["active", "inactive", "pending"]
        )

        result = StatusConstraint.validate("active")
        assert result.valid is True

        result = StatusConstraint.validate("invalid")
        assert result.valid is False

        result = StatusConstraint.validate("act")
        assert result.valid is False
        assert result.is_partial is True
        assert "active" in result.suggestions


class TestValidationHelpers:
    """Tests for validation helper functions."""

    def test_validate_tool_input_when_valid_then_passes(self) -> None:
        result = validate_tool_input("YQ_PATH", ".name")
        assert result.valid is True

    def test_validate_tool_input_when_invalid_then_fails(self) -> None:
        result = validate_tool_input("YQ_PATH", "invalid")
        assert result.valid is False

    def test_validate_tool_input_when_raise_flag_then_raises(self) -> None:
        from fastmcp.exceptions import ToolError

        with pytest.raises(ToolError):
            validate_tool_input("YQ_PATH", "invalid", raise_on_invalid=True)

    def test_get_constraint_hint_when_valid_then_returns_none(self) -> None:
        hint = get_constraint_hint("YQ_PATH", ".name")
        assert hint is None

    def test_get_constraint_hint_when_invalid_then_returns_hint(self) -> None:
        hint = get_constraint_hint("YQ_PATH", "users")
        assert hint is not None
        assert "." in hint  # Should mention the missing dot
