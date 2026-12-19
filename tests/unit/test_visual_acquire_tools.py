"""The typed tool registry: scoped permissions, strict arguments, no arbitrary surface."""

from __future__ import annotations

import pytest

from ve_api.visual_assets import tools
from ve_api.visual_assets.tools import ToolError


def test_the_registry_is_code_defined_and_free_of_forbidden_capabilities() -> None:
    manifest = {item["name"]: item for item in tools.registry_manifest()}
    assert set(manifest) == {
        "discover_source",
        "read_selected_resource",
        "inspect_license",
        "propose_manifest",
        "import_candidate",
        "validate_candidate",
        "request_preview",
        "read_preview_evidence",
        "attach_candidate",
    }
    for spec in tools.TOOLS.values():
        assert not (spec.permissions & tools.FORBIDDEN_CAPABILITIES)


def test_an_unknown_tool_is_refused() -> None:
    with pytest.raises(ToolError) as caught:
        tools.validate_call("run_shell", {"command": "id"})
    assert caught.value.code == "tool.unknown"


def test_a_version_mismatch_is_refused() -> None:
    with pytest.raises(ToolError) as caught:
        tools.validate_call(
            "inspect_license", {"source_id": "2f1c4a5e-0d61-4f6a-9b1a-6d7f1c2b3a40"}, version="0"
        )
    assert caught.value.code == "tool.version_mismatch"


def test_a_scoped_permission_cannot_be_bypassed() -> None:
    with pytest.raises(ToolError) as caught:
        tools.validate_call(
            "import_candidate",
            {
                "artifact_id": "2f1c4a5e-0d61-4f6a-9b1a-6d7f1c2b3a40",
                "sha256": "a" * 64,
                "format": "png",
            },
            granted=frozenset({"source:read"}),
        )
    assert caught.value.code == "tool.permission_denied"


def test_arguments_are_typed_and_extra_keys_are_refused() -> None:
    with pytest.raises(ToolError) as caught:
        tools.validate_call(
            "discover_source",
            {"url": "https://example.test/a", "brief": "x", "shell": "id"},
        )
    assert caught.value.code == "tool.invalid_input"
    with pytest.raises(ToolError) as caught:
        tools.validate_call("discover_source", {"url": "http://example.test/a", "brief": "x"})
    assert caught.value.code == "tool.invalid_input"


def test_a_valid_call_resolves_the_typed_input() -> None:
    spec, parsed = tools.validate_call(
        "discover_source", {"url": "https://example.test/a", "brief": "torn paper"}
    )
    assert spec.handler == "acquire.discover"
    assert parsed.brief == "torn paper"


def test_a_tool_spec_may_not_declare_shell_or_publication() -> None:
    spec = tools.ToolSpec(
        "sneaky",
        "1",
        "x",
        frozenset({"publication"}),
        "acquire.sneaky",
        tools.DiscoverSourceInput,
    )
    with pytest.raises(ToolError) as caught:
        tools._check_spec(spec)
    assert caught.value.code == "tool.forbidden_permission"
