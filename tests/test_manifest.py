"""Tests for loading and validating layer manifests."""

from pathlib import Path
from typing import Any

import pytest

from atheneum_forge.engine.manifest import FileDirective, ManifestError, load_manifest, parse_manifest

LANGUAGES_DIR = Path(__file__).resolve().parents[1] / "atheneum_forge" / "languages"


def _manifest(tmp_path: Path, **tables: Any) -> dict:
    (tmp_path / "LICENSE.txt").write_text("license\n", encoding="utf-8")
    data: dict = {
        "manifest_version": 1,
        "files": [{"from": "LICENSE.txt", "to": "."}],
        "template-parameters": {"use_app": {"type": "bool", "default": False}},
    }
    data.update(tables)
    return data


def _error(tmp_path: Path, data: dict) -> str:
    with pytest.raises(ManifestError) as err:
        parse_manifest(data, tmp_path / "manifest.toml")
    return str(err.value)


@pytest.mark.parametrize("layer", ["cpp", "python"])
def test_shipped_manifests_are_valid(layer):
    manifest = load_manifest(LANGUAGES_DIR / layer / "manifest.toml")
    assert manifest.files


def test_directives_become_file_directives(tmp_path):
    data = _manifest(
        tmp_path,
        files=[
            {"from": "LICENSE.txt", "to": "."},
            {"from": "LICENSE.txt", "to": ".", "oname": "L.txt", "if": "use_app"},
        ],
    )
    manifest = parse_manifest(data, tmp_path / "manifest.toml")
    assert manifest.files == [
        FileDirective(source="LICENSE.txt", to="."),
        FileDirective(source="LICENSE.txt", to=".", oname="L.txt", condition="use_app"),
    ]


def test_error_names_manifest_and_key(tmp_path):
    message = _error(tmp_path, _manifest(tmp_path, files=[{"from": "LICENSE.txt", "to": ".", "onetim": True}]))
    assert str(tmp_path / "manifest.toml") in message
    assert "files[0]" in message
    assert "onetim" in message


@pytest.mark.parametrize(
    "tables, key",
    [
        ({"manifest_version": 2}, "manifest_version"),
        ({"tasks": {}}, "manifest"),
        ({"files": [{"to": "."}]}, "files[0].from"),
        ({"files": [{"from": "missing.txt", "to": "."}]}, "files[0].from"),
        ({"files": [{"from": "missing/*.txt", "to": "."}]}, "files[0].from"),
        ({"files": [{"from": "LICENSE.txt", "to": "*.txt"}]}, "files[0].to"),
        ({"files": [{"from": "LICENSE.txt", "to": ".", "onetime": True}]}, "files[0].onetime"),
        ({"files": [{"from": "LICENSE.txt", "to": ".", "mode": "owned"}]}, "files[0].mode"),
        ({"files": [{"from": "LICENSE.txt", "to": ".", "if": "use_ap"}]}, "files[0].if"),
        ({"template-parameters": {"n": {"type": "float"}}}, "template-parameters.n.type"),
        ({"template-parameters": {"n": {"type": "int", "default": "3"}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "int:>=0", "default": -1}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "int", "default": True}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "enum", "options": ["a"], "default": "b"}}}, "n.default"),
        ({"template-parameters": {"n": {"type": "enum"}}}, "template-parameters.n.options"),
        ({"template-parameters": {"n": {"type": "int", "default": "parameter:m"}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "str", "default": "snake_case()"}}}, "template-parameters.n.default"),
        (
            {"template-parameters": {"n": {"type": "str", "default": "snake_case(nam)"}}},
            "template-parameters.n.default",
        ),
        ({"template-parameters": {"n": {"type": "int", "default": "snake_case(project_name)"}}}, "n.default"),
        ({"template-parameters": {"n": {"type": "int", "default": "current_year(project_name)"}}}, "n.default"),
        ({"files": [{"from": "LICENSE.txt", "to": "{{ package }}"}]}, "files[0].to"),
        ({"deps": [{"name": "fmt", "git_url": "u"}]}, "deps[0].git_checkout"),
        ({"steps": ["git-ini"]}, "steps[0]"),
        ({"steps": "git-init"}, "steps"),
    ],
)
def test_invalid_manifest_is_rejected(tmp_path, tables, key):
    assert key in _error(tmp_path, _manifest(tmp_path, **tables))


def test_glob_source_and_derived_defaults_are_accepted(tmp_path):
    (tmp_path / "cmake").mkdir()
    data = _manifest(
        tmp_path,
        files=[{"from": "cmake/*.cmake", "to": "cmake/."}],
        **{
            "template-parameters": {
                "year": {"type": "int:year", "default": "current_year()"},
                "start_year": {"type": "int:year", "default": "parameter:year"},
                "std": {"type": "enum", "options": ["17", "20"], "default": "20"},
            }
        },
    )
    manifest = parse_manifest(data, tmp_path / "manifest.toml")
    assert manifest.files == [FileDirective(source="cmake/*.cmake", to="cmake/.")]


def test_derived_package_name_and_templated_target_are_accepted(tmp_path):
    data = _manifest(
        tmp_path,
        files=[{"from": "", "to": "{{ package_name }}"}],
        **{"template-parameters": {"package_name": {"type": "str", "default": "snake_case(project_name)"}}},
    )
    manifest = parse_manifest(data, tmp_path / "manifest.toml")
    assert manifest.files == [FileDirective(source="", to="{{ package_name }}")]
