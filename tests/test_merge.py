"""Tests for the dictionary merge strategy in atheneum_forge.engine.merge."""

from pathlib import Path

from atheneum_forge.engine import merge
from atheneum_forge.engine.config import read_toml


def _merge_toml(tmp_path: Path, source: str, destination: str) -> dict:
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "pyproject.toml").write_text(source, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(destination, encoding="utf-8")
    merged = merge.dict_merge(tmp_path / "source" / "pyproject.toml", tmp_path / "pyproject.toml").getvalue()
    (tmp_path / "merged.toml").write_text(merged, encoding="utf-8")
    return read_toml(tmp_path / "merged.toml")


def test_dict_merge_adds_missing_keys(tmp_path):
    merged = _merge_toml(tmp_path, '[project]\nname = "a"\nversion = "0.1.0"\n', '[project]\nname = "a"\n')
    assert merged["project"] == {"name": "a", "version": "0.1.0"}


def test_dict_merge_leaves_out_keys_the_destination_lists_as_dynamic(tmp_path):
    merged = _merge_toml(
        tmp_path,
        '[project]\nname = "a"\nversion = "0.1.0"\ndescription = "new"\n',
        '[project]\nname = "a"\ndynamic = ["version", "description"]\n',
    )
    assert merged["project"] == {"name": "a", "dynamic": ["version", "description"]}
