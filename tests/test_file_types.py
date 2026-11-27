"""Tests for the shared file-types table."""

from pathlib import Path, PurePath

import pytest

from atheneum_forge.engine.file_types import FileType, file_type_for, file_types
from atheneum_forge.engine.manifest import ManifestError


@pytest.mark.parametrize(
    "name, expected",
    [
        ("src/widget.cpp", FileType("text", "//")),
        ("include/demo/demo.h", FileType("text", "//")),
        ("pyproject.toml", FileType("dict", "#")),
        ("pyproject.toml.j2", FileType("dict", "#")),
        ("CMakeLists.txt", FileType("text", "#")),
        (".clang-tidy", FileType("text", "#")),
        ("config.json.txt", FileType("text", "#")),
    ],
)
def test_file_type_uses_last_listed_suffix(name, expected):
    assert file_type_for(PurePath(name)) == expected


def test_file_types_rejects_unknown_strategy(tmp_path):
    table = tmp_path / "file-types.toml"
    table.write_text('[""]\nstrategy = "text"\ncomment = "#"\n[toml]\nstrategy = "three-way"\n', encoding="utf-8")
    with pytest.raises(ManifestError, match="toml.strategy"):
        file_types(Path(table))


def test_file_types_requires_complete_default(tmp_path):
    table = tmp_path / "file-types.toml"
    table.write_text('[""]\nstrategy = "text"\n', encoding="utf-8")
    with pytest.raises(ManifestError, match="comment"):
        file_types(Path(table))
