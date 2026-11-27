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
        "static": [{"from": "LICENSE.txt", "to": "."}],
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
    assert manifest.static
    assert manifest.template


def test_directives_become_file_directives(tmp_path):
    data = _manifest(tmp_path, template=[{"from": "LICENSE.txt", "to": ".", "oname": "L.txt", "if": "use_app"}])
    manifest = parse_manifest(data, tmp_path / "manifest.toml")
    assert manifest.static == [FileDirective(source="LICENSE.txt", to=".")]
    assert manifest.template == [FileDirective(source="LICENSE.txt", to=".", oname="L.txt", condition="use_app")]


def test_error_names_manifest_and_key(tmp_path):
    message = _error(tmp_path, _manifest(tmp_path, static=[{"from": "LICENSE.txt", "to": ".", "onetim": True}]))
    assert str(tmp_path / "manifest.toml") in message
    assert "static[0]" in message
    assert "onetim" in message


@pytest.mark.parametrize(
    "tables, key",
    [
        ({"manifest_version": 2}, "manifest_version"),
        ({"tasks": {}}, "manifest"),
        ({"static": [{"to": "."}]}, "static[0].from"),
        ({"static": [{"from": "missing.txt", "to": "."}]}, "static[0].from"),
        ({"static": [{"from": "missing/*.txt", "to": "."}]}, "static[0].from"),
        ({"static": [{"from": "LICENSE.txt", "to": "*.txt"}]}, "static[0].to"),
        ({"static": [{"from": "LICENSE.txt", "to": ".", "onetime": "yes"}]}, "static[0].onetime"),
        ({"template": [{"from": "LICENSE.txt", "to": ".", "if": "use_ap"}]}, "template[0].if"),
        ({"template-parameters": {"n": {"type": "float"}}}, "template-parameters.n.type"),
        ({"template-parameters": {"n": {"type": "int", "default": "3"}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "int:>=0", "default": -1}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "int", "default": True}}}, "template-parameters.n.default"),
        ({"template-parameters": {"n": {"type": "enum", "options": ["a"], "default": "b"}}}, "n.default"),
        ({"template-parameters": {"n": {"type": "enum"}}}, "template-parameters.n.options"),
        ({"template-parameters": {"n": {"type": "int", "default": "parameter:m"}}}, "template-parameters.n.default"),
        ({"deps": [{"name": "fmt", "git_url": "u"}]}, "deps[0].git_checkout"),
        ({"update-strategies": {"toml": "three-way"}}, "update-strategies.toml"),
    ],
)
def test_invalid_manifest_is_rejected(tmp_path, tables, key):
    assert key in _error(tmp_path, _manifest(tmp_path, **tables))


def test_glob_source_and_derived_defaults_are_accepted(tmp_path):
    (tmp_path / "cmake").mkdir()
    data = _manifest(
        tmp_path,
        static=[{"from": "cmake/*.cmake", "to": "cmake/."}],
        **{
            "template-parameters": {
                "year": {"type": "int:year", "default": "current_year()"},
                "start_year": {"type": "int:year", "default": "parameter:year"},
                "std": {"type": "enum", "options": ["17", "20"], "default": "20"},
            }
        },
    )
    manifest = parse_manifest(data, tmp_path / "manifest.toml")
    assert manifest.static == [FileDirective(source="cmake/*.cmake", to="cmake/.")]
