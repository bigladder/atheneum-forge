# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Look up the merge strategy and line-comment characters for a file from the shared file-types table."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePath

from . import config as forge_config
from . import merge
from .manifest import ManifestError

FILE_TYPES_PATH = Path(__file__).resolve().parents[1] / "file-types.toml"
FILE_TYPE_KEYS = {"strategy", "comment"}


@dataclass(frozen=True)
class FileType:
    strategy: str
    comment: str


@cache
def file_types(path: Path = FILE_TYPES_PATH) -> dict[str, FileType]:
    """Read and validate the file-types table, filling each suffix entry's missing values from the "" entry."""
    table = forge_config.read_toml(path)
    if "" not in table:
        raise ManifestError(path, '""', "the default entry is required")
    for suffix, entry in table.items():
        unknown = sorted(set(entry) - FILE_TYPE_KEYS)
        if unknown:
            raise ManifestError(path, suffix, f"unknown keys {unknown}; allowed keys are {sorted(FILE_TYPE_KEYS)}")
        if entry.get("strategy", "text") not in merge.strategies:
            raise ManifestError(path, f"{suffix}.strategy", f"must be one of {sorted(merge.strategies)}")
        if not isinstance(entry.get("comment", ""), str):
            raise ManifestError(path, f"{suffix}.comment", "must be a string")
    default = table[""]
    if set(default) != FILE_TYPE_KEYS:
        raise ManifestError(path, '""', f"must set {sorted(FILE_TYPE_KEYS)}")
    return {suffix: FileType(**{**default, **entry}) for suffix, entry in table.items()}


def file_type_for(file_path: PurePath) -> FileType:
    """Return the entry for the last suffix of file_path that has one, or the default entry."""
    types = file_types()
    for suffix in reversed(file_path.suffixes):
        if suffix.lstrip(".") in types:
            return types[suffix.lstrip(".")]
    return types[""]
