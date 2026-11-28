# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Load a layer's manifest.toml and validate it against the manifest schema.

Errors name the manifest file and the offending key, so they are addressed to the manifest's author.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config as forge_config
from . import steps
from .errors import ManifestError

MANIFEST_VERSION = 1
TO_PATH_VARIABLE = re.compile(r"\{\{\s*(\w+)\s*\}\}")
PARAMETER_TYPES = {"str", "str:glob", "int", "int:year", "int:>=0", "bool", "enum"}
PARAMETER_KEYS = {"type", "default", "options", "required", "private"}
DIRECTIVE_KEYS = {"from", "to", "oname", "mode", "add_owner_copyright", "if", "override"}
FILE_MODES = ("managed", "merge", "onetime")
DEFAULT_FILE_MODE = "merge"
DEPENDENCY_KEYS = {"name", "git_url", "git_checkout", "add_to_cmake", "link_library_spec"}
TOP_LEVEL_KEYS = {"manifest_version", "extends", "mix_in", "files", "template-parameters", "deps", "steps"}


@dataclass(frozen=True)
class FileDirective:
    """One entry of a manifest's files list.

    `source` is the manifest's `from` path, relative to the layer directory, and may end in a glob.
    `to` is a directory relative to the project, in which `{{ parameter }}` is replaced by the parameter's
    configured value. `condition` names a bool parameter that must be true
    for the file to be generated. `mode` sets who owns the generated file: forge overwrites a managed
    file on every run, merges new content into a merge file, and creates a onetime file only once.
    `override` lets the directive replace the files that an earlier layer generates at the same targets.
    `layer_dir` is the directory of the layer whose manifest holds the directive.
    """

    source: str
    to: str
    oname: str | None = None
    mode: str = DEFAULT_FILE_MODE
    add_owner_copyright: bool = False
    condition: str | None = None
    override: bool = False
    layer_dir: Path = field(default=Path(), compare=False)


@dataclass
class Manifest:
    """A validated manifest. `parameters` and `deps` keep the manifest's tables, which engine.config consumes.
    `steps` names the built-in steps of engine.steps that run after files are generated, in order.
    `extends` names the layers whose manifests come before this one. A `mix_in` layer adds to a project type and
    is not a project type itself."""

    path: Path = Path()
    version: int = MANIFEST_VERSION
    files: list[FileDirective] = field(default_factory=list)
    parameters: dict[str, dict] = field(default_factory=dict)
    deps: list[dict] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    extends: list[str] = field(default_factory=list)
    mix_in: bool = False


def load_manifest(manifest_path: Path, inherited: dict[str, dict] | None = None) -> Manifest:
    """Read and validate the manifest at manifest_path; source paths are checked against its directory."""
    return parse_manifest(forge_config.read_toml(manifest_path), manifest_path, inherited)


def parse_manifest(data: dict, manifest_path: Path, inherited: dict[str, dict] | None = None) -> Manifest:
    """Validate manifest data read from manifest_path and build a Manifest from it.

    `inherited` holds the parameters of the layers the manifest extends; references to parameters may name them.
    """
    _check_keys(data, TOP_LEVEL_KEYS, manifest_path, "manifest")
    version = data.get("manifest_version")
    if version != MANIFEST_VERSION:
        raise ManifestError(manifest_path, "manifest_version", f"must be {MANIFEST_VERSION}, found {version!r}")
    extends = data.get("extends", [])
    if not isinstance(extends, list) or not all(isinstance(name, str) for name in extends):
        raise ManifestError(manifest_path, "extends", "must be a list of layer names")
    mix_in = data.get("mix_in", False)
    _check_type(mix_in, bool, manifest_path, "mix_in")

    parameters = _parse_parameters(data.get("template-parameters", {}), manifest_path, inherited or {})
    known = {**(inherited or {}), **parameters}
    source_dir = manifest_path.parent
    return Manifest(
        path=manifest_path,
        version=version,
        files=_parse_directives(data.get("files", []), "files", known, source_dir, manifest_path),
        parameters=parameters,
        deps=_parse_deps(data.get("deps", []), manifest_path),
        steps=_parse_steps(data.get("steps", []), manifest_path),
        extends=extends,
        mix_in=mix_in,
    )


def _check_keys(table: Any, allowed: set[str], manifest_path: Path, key: str) -> None:
    if not isinstance(table, dict):
        raise ManifestError(manifest_path, key, "must be a table")
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ManifestError(manifest_path, key, f"unknown keys {unknown}; allowed keys are {sorted(allowed)}")


def _check_type(value: Any, expected: type, manifest_path: Path, key: str) -> None:
    if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
        raise ManifestError(manifest_path, key, f"must be of type {expected.__name__}, found {value!r}")


def _parse_parameters(tables: Any, manifest_path: Path, inherited: dict[str, dict]) -> dict[str, dict]:
    _check_keys(tables, set(tables) if isinstance(tables, dict) else set(), manifest_path, "template-parameters")
    for name, table in tables.items():
        key = f"template-parameters.{name}"
        _check_keys(table, PARAMETER_KEYS, manifest_path, key)
        data_type = table.get("type")
        if data_type not in PARAMETER_TYPES:
            raise ManifestError(manifest_path, f"{key}.type", f"must be one of {sorted(PARAMETER_TYPES)}")
        for flag in ("required", "private"):
            if flag in table:
                _check_type(table[flag], bool, manifest_path, f"{key}.{flag}")
        if data_type == "enum":
            options = table.get("options")
            if not isinstance(options, list) or not options or not all(isinstance(o, str) for o in options):
                raise ManifestError(manifest_path, f"{key}.options", "must be a non-empty list of strings")
        elif "options" in table:
            raise ManifestError(manifest_path, f"{key}.options", "is allowed only for enum parameters")
        if "default" in table:
            _check_default(name, table, {**inherited, **tables}, manifest_path)
    return tables


def _check_default(name: str, table: dict, tables: dict, manifest_path: Path) -> None:
    key = f"template-parameters.{name}.default"
    default = table["default"]
    data_type = table["type"]
    if isinstance(default, str) and default.startswith("parameter:"):
        referenced = default.removeprefix("parameter:")
        if referenced not in tables or "default" not in tables[referenced]:
            raise ManifestError(
                manifest_path, key, f"refers to {referenced!r}, which is not a parameter with a default"
            )
        return
    derivation = forge_config.parse_derivation(default)
    if derivation is not None:
        _check_derivation(*derivation, data_type, tables, manifest_path, key)
        return
    if data_type.startswith("int"):
        _check_type(default, int, manifest_path, key)
        if data_type == "int:>=0" and default < 0:
            raise ManifestError(manifest_path, key, f"must be at least 0, found {default}")
    elif data_type == "bool":
        _check_type(default, bool, manifest_path, key)
    else:
        _check_type(default, str, manifest_path, key)
        if data_type == "enum" and default not in table["options"]:
            raise ManifestError(manifest_path, key, f"must be one of the options {table['options']}")


def _check_derivation(  # noqa: PLR0913, PLR0917
    function: str, argument: str, data_type: str, tables: dict, manifest_path: Path, key: str
) -> None:
    derivation = forge_config.DERIVATIONS[function]
    if derivation.takes_argument and not argument:
        raise ManifestError(manifest_path, key, f"{function}() needs the name of a parameter as its argument")
    if not derivation.takes_argument and argument:
        raise ManifestError(manifest_path, key, f"{function}() takes no argument")
    if argument and argument not in tables and argument != "project_name":
        raise ManifestError(manifest_path, key, f"refers to {argument!r}, which is not a parameter")
    expected = int if data_type.startswith("int") else bool if data_type == "bool" else str
    if derivation.result_type is not expected:
        raise ManifestError(
            manifest_path, key, f"{function}() gives a {derivation.result_type.__name__}, not a {data_type}"
        )


def _parse_directives(  # noqa: PLR0912
    entries: Any, list_name: str, parameters: dict[str, dict], source_dir: Path, manifest_path: Path
) -> list[FileDirective]:
    if not isinstance(entries, list):
        raise ManifestError(manifest_path, list_name, "must be a list of tables")
    directives = []
    for index, entry in enumerate(entries):
        key = f"{list_name}[{index}]"
        if isinstance(entry, dict) and "onetime" in entry:
            raise ManifestError(manifest_path, f"{key}.onetime", 'is replaced by mode = "onetime"')
        _check_keys(entry, DIRECTIVE_KEYS, manifest_path, key)
        for required in ("from", "to"):
            if required not in entry:
                raise ManifestError(manifest_path, f"{key}.{required}", "is required")
            _check_type(entry[required], str, manifest_path, f"{key}.{required}")
        if "oname" in entry:
            _check_type(entry["oname"], str, manifest_path, f"{key}.oname")
        if entry.get("mode", DEFAULT_FILE_MODE) not in FILE_MODES:
            raise ManifestError(manifest_path, f"{key}.mode", f"must be one of {list(FILE_MODES)}")
        for flag in ("add_owner_copyright", "override"):
            if flag in entry:
                _check_type(entry[flag], bool, manifest_path, f"{key}.{flag}")
        if "*" in entry["to"]:
            raise ManifestError(manifest_path, f"{key}.to", "must be a directory, not a glob")
        for name in TO_PATH_VARIABLE.findall(entry["to"]):
            if name not in parameters and name != "project_name":
                raise ManifestError(manifest_path, f"{key}.to", f"refers to {name!r}, which is not a parameter")
        condition = entry.get("if")
        if condition is not None and parameters.get(condition, {}).get("type") != "bool":
            raise ManifestError(manifest_path, f"{key}.if", f"{condition!r} is not a bool parameter")
        _check_source_exists(entry["from"], source_dir, manifest_path, f"{key}.from")
        directives.append(
            FileDirective(
                source=entry["from"],
                to=entry["to"],
                oname=entry.get("oname"),
                mode=entry.get("mode", DEFAULT_FILE_MODE),
                add_owner_copyright=entry.get("add_owner_copyright", False),
                condition=condition,
                override=entry.get("override", False),
                layer_dir=source_dir,
            )
        )
    return directives


def _check_source_exists(source: str, source_dir: Path, manifest_path: Path, key: str) -> None:
    fixed: list[str] = []
    for piece in source.split("/"):
        if "*" in piece:
            break
        fixed.append(piece)
    path = source_dir.joinpath(*fixed)
    if not path.exists():
        raise ManifestError(manifest_path, key, f"{path} does not exist")


def _parse_deps(entries: Any, manifest_path: Path) -> list[dict]:
    if not isinstance(entries, list):
        raise ManifestError(manifest_path, "deps", "must be an array of tables")
    for index, entry in enumerate(entries):
        key = f"deps[{index}]"
        _check_keys(entry, DEPENDENCY_KEYS, manifest_path, key)
        for required in ("name", "git_url", "git_checkout"):
            if required not in entry:
                raise ManifestError(manifest_path, f"{key}.{required}", "is required")
            _check_type(entry[required], str, manifest_path, f"{key}.{required}")
        if "add_to_cmake" in entry:
            _check_type(entry["add_to_cmake"], bool, manifest_path, f"{key}.add_to_cmake")
        if "link_library_spec" in entry:
            _check_type(entry["link_library_spec"], str, manifest_path, f"{key}.link_library_spec")
    return entries


def _parse_steps(names: Any, manifest_path: Path) -> list[str]:
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ManifestError(manifest_path, "steps", "must be a list of step names")
    for index, name in enumerate(names):
        if name not in steps.STEPS:
            raise ManifestError(manifest_path, f"steps[{index}]", f"{name!r} is not one of {sorted(steps.STEPS)}")
    return names
