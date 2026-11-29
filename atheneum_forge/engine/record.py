# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""The record of the last run of forge on a project, kept in .forge/record.toml.

The record holds the forge version and layers of the run, the settings it used, and two hashes for each generated
file: one of the content the layer generated and one of the content forge left in the project. A hash is a short
fingerprint of a file's content. The next run compares against them to report changed settings, managed files
that were edited, files that are no longer generated, and one-time files that the current settings would
generate differently.
"""

import hashlib
import importlib.metadata
from dataclasses import dataclass, field
from pathlib import Path

import tomli_w

from .config import read_toml
from .errors import ConfigurationInvalidError

RECORD_FILE = Path(".forge") / "record.toml"
RECORD_HEADER = "# Written by forge after each run, to compare the next run against. Commit it with the project.\n"


@dataclass(frozen=True)
class RecordedFile:
    """Hashes of the content the layer generated for a file and of the content forge left in the project."""

    generated: str
    written: str


@dataclass
class Record:
    """What one run of forge used and produced; files are keyed by their path relative to the project."""

    forge_version: str = ""
    layers: list[str] = field(default_factory=list)
    settings: dict = field(default_factory=dict)
    files: dict[str, RecordedFile] = field(default_factory=dict)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def forge_version() -> str:
    """The installed version of atheneum-forge, or "unknown" when it is not installed as a package."""
    try:
        return importlib.metadata.version("atheneum-forge")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def read_record(project_dir: Path) -> Record | None:
    """Read the project's record, or return None when the project has none.

    Raises:
        ConfigurationInvalidError: the record is not valid TOML
    """
    path = project_dir / RECORD_FILE
    if not path.is_file():
        return None
    try:
        data = read_toml(path)
    except RuntimeError as err:
        raise ConfigurationInvalidError(f"{path} is not valid TOML. Delete it to start a new record.") from err
    files = {
        name: RecordedFile(str(entry.get("generated", "")), str(entry.get("written", "")))
        for name, entry in data.get("files", {}).items()
    }
    return Record(str(data.get("forge_version", "")), list(data.get("layers", [])), data.get("settings", {}), files)


def write_record(project_dir: Path, record: Record) -> None:
    path = project_dir / RECORD_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "forge_version": record.forge_version,
        "layers": record.layers,
        "settings": record.settings,
        "files": {name: {"generated": f.generated, "written": f.written} for name, f in sorted(record.files.items())},
    }
    path.write_text(RECORD_HEADER + tomli_w.dumps(data), encoding="utf-8")
