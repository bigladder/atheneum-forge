"""Tests for discovering layers in the registry."""

import pytest

from atheneum_forge.engine import registry


def _layer(root, name):
    (root / name).mkdir(parents=True)
    (root / name / "manifest.toml").write_text("manifest_version = 1\n", encoding="utf-8")
    return root / name


def test_shipped_layers_are_found():
    assert registry.layer_names() == ["base", "cpp", "cpp-python", "python"]
    assert registry.project_types() == ["cpp", "cpp-python", "python"]
    assert registry.compose(["python"]).steps == ["git-init", "pre-commit-uv"]
    assert registry.compose(["cpp-python"]).steps == ["git-init", "vendor-submodules", "pre-commit-uv"]


def test_folders_without_a_manifest_are_not_layers(tmp_path):
    _layer(tmp_path, "rust")
    (tmp_path / "notes").mkdir()
    assert registry.layer_names((tmp_path,)) == ["rust"]


def test_earlier_search_path_hides_layer_of_same_name(tmp_path):
    first = _layer(tmp_path / "first", "cpp")
    _layer(tmp_path / "second", "cpp")
    _layer(tmp_path / "second", "rust")
    assert registry.layer_directories((tmp_path / "first", tmp_path / "second"))["cpp"] == first
    assert registry.layer_names((tmp_path / "first", tmp_path / "second")) == ["cpp", "rust"]


def test_unknown_layer_names_the_known_layers():
    with pytest.raises(registry.UnknownLayerError, match=r"'cobol'.*\['cpp', 'cpp-python', 'python'\]"):
        registry.layer_directory("cobol")
