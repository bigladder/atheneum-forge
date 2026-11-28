# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

"""Create, read, and complete forge.toml project configurations from manifest template parameters."""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePath
from typing import Any

import tomli_w

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore [no-redef] # for Python <3.11

log = logging.getLogger("forge")

UNDEFAULTED_PARAMETERS = {"project_name", "project_type", "layers", "deps", "skip"}
DERIVATION_PATTERN = re.compile(r"(?P<function>\w+)\((?P<argument>\w*)\)")


def snake_case(name: str) -> str:
    """Lower-case name and join its words, separated by '-', '_', or '.', with single underscores."""
    return re.sub(r"[-_.]+", "_", name).lower()


@dataclass(frozen=True)
class Derivation:
    """A function that a parameter default may name, as `function()` or `function(parameter)`."""

    function: Callable[..., Any]
    takes_argument: bool
    result_type: type


DERIVATIONS = {
    "current_year": Derivation(lambda: datetime.now().year, False, int),
    "snake_case": Derivation(snake_case, True, str),
}


def parse_derivation(default: Any) -> tuple[str, str] | None:
    """Return the function name and argument of a default that names a derivation, otherwise None."""
    if not isinstance(default, str):
        return None
    match = DERIVATION_PATTERN.fullmatch(default)
    if match is None or match["function"] not in DERIVATIONS:
        return None
    return match["function"], match["argument"]


def derive_default_parameter(defaults: dict, key: str, all_files: set | None = None, values: dict | None = None) -> Any:
    """Derive default parameters, running any computations.

    Args:
        defaults (dict): the dictionary of default parameters
        key (str): the key to fetch
        all_files (set | None, optional): maps a relative dir path to files in that dir
        - e.g., {".": ["README.md"], "src": ["main.cpp"], "test": ["test.cpp"]}
        values (dict | None, optional): configured values, which a derivation's argument takes before its default
    Raises:
        TypeError:
        RuntimeError:

    Returns:
        Any: the processed default
    """
    if key not in defaults:
        return None
    d = defaults[key].get("default", None)
    if isinstance(d, str) and d.startswith("parameter:"):
        d = defaults[re.sub("parameter:", "", d)]["default"]
    derivation = parse_derivation(d)
    if derivation is not None:
        function, argument = derivation
        if argument:
            if values is not None and argument in values:
                argument_value = values[argument]
            else:
                argument_value = derive_default_parameter(defaults, argument, all_files, values)
            d = DERIVATIONS[function].function(argument_value)
        else:
            d = DERIVATIONS[function].function()
    data_type = defaults[key].get("type", None)
    if data_type == "str:glob" and all_files is not None:
        matched = []
        for file_path in all_files:
            if PurePath(file_path).match(d):
                matched.append(
                    {
                        "path": file_path,
                        "name": str(PurePath(file_path).name),
                        "code_path": re.sub("^include/", "", file_path),
                    }
                )
        d = sorted(matched, key=lambda m: m["path"])
    return d


def create_config_toml(manifest: dict, project_name: str, all_files: set | None = None, project_type: str = "") -> str:
    """Create config TOML data from the given manifest, naming the project and, if given, its project type."""
    params = dict(manifest.get("template-parameters", {}))
    params["project_name"] = {"type": "str", "required": True, "default": project_name}
    if project_type:
        params["project_type"] = {"type": "str", "required": True, "default": project_type}
    configuration_entries = []
    for p in sorted(params.keys()):
        is_private = params[p].get("private", False)
        if is_private:
            continue
        if "default" in params[p]:
            d = derive_default_parameter(params, p, all_files)
            value_str = tomli_w.dumps({p: d}).strip()
            if params[p].get("required", False):
                configuration_entries.append(f"{value_str}")
            else:
                configuration_entries.append(f"# {value_str}")
        else:
            configuration_entries.append(f"{p} = # <-- {params[p]['type']}")
    dependencies = manifest.get("deps", [])
    dep_strings = []
    if dependencies and dependencies[0]:
        deps = sorted(dependencies, key=lambda d: d["name"])
        for dep in deps:
            dep_strings.append("[[deps]]")
            dep_strings.append(f'name = "{dep["name"]}"')
            dep_strings.append(f'git_url = "{dep["git_url"]}"')
            dep_strings.append(f'git_checkout = "{dep["git_checkout"]}"')
            if "add_to_cmake" in dep and dep["add_to_cmake"]:
                dep_strings.append("add_to_cmake = true")
            else:
                dep_strings.append("add_to_cmake = false")
            if "link_library_spec" in dep and len(dep["link_library_spec"]) > 0:
                dep_strings.append(f'link_library_spec = "{dep["link_library_spec"]}"')
    dep_strings.append(
        """
# [[deps]]
# name = "" # <- name of the dependency; vendor/<name>
# git_url = "" # <- add the url used to checkout this repository
# git_checkout = "" # <- add the branch, sha, or tag to check out
# add_to_cmake = true # <- if true, add to CMakeLists.txt files
# link_library_spec = "" # <- how library should appear in target_link_library(.); if blank, use project name
    """.strip()
    )
    postfix = "\n".join(dep_strings)
    return "\n".join(configuration_entries) + "\n" + postfix + "\n"


def merge_defaults_into_config(config: dict, manifest_defaults: dict, target_files: set | None = None) -> dict:  # noqa: PLR0912
    """Collect all available configuration parameters and their correct values."""
    result = {}
    # For every attribute in the user-supplied configuration, check that the attribute is
    # 1. available in the manifest and
    # 2. of the type indicated by the manifest
    for p in config.keys():  # noqa: PLC0206
        if p not in manifest_defaults:
            if p not in UNDEFAULTED_PARAMETERS:
                log.warning(f"Unrecognized key '{p}' in config")
            else:
                result[p] = config[p]
        else:
            data_type = manifest_defaults[p].get("type", None)
            v = config[p]
            result[p] = v
            if isinstance(data_type, str):
                type_error = f"Type mismatch in attribute {p}\n... expected type: {data_type}\n... actual value : {v!r}"
                if data_type.startswith("str") and not isinstance(v, str):
                    raise TypeError(type_error)
                if data_type.startswith("int") and (not isinstance(v, int) or isinstance(v, bool)):
                    raise TypeError(type_error)
                if data_type == "int:>=0" and isinstance(v, int) and v < 0:
                    raise TypeError(type_error)
                if data_type == "bool" and not isinstance(v, bool):
                    raise TypeError(type_error)
                if data_type.startswith("enum"):
                    if not isinstance(v, str):
                        raise TypeError(type_error)
                    options = manifest_defaults[p].get("options", [])
                    if v not in options:
                        raise TypeError(f"{p} must be one of {options}, not {v!r}")
    # For every attribute in the manifest, if it isn't called out in the user-supplied
    # config, populate its value with a correct default.
    for k, v in manifest_defaults.items():
        if k not in config:
            if "default" not in v:
                raise TypeError(f"Missing required config parameter '{k}'")
            result[k] = derive_default_parameter(manifest_defaults, k, target_files, result)
    return result


def read_toml(input_file: Path) -> dict:
    """Read and return a dictionary from toml file.

    Args:
        input_file (Path): Input .toml file path

    Raises:
        RuntimeError: Badly configured input file.
        FileNotFoundError: No input file.

    Returns:
        dict: Key-value pairs extracted from toml format.
    """
    if input_file.is_file():
        try:
            with open(input_file, "rb") as fid:
                output = tomllib.load(fid)
                return output
        except tomllib.TOMLDecodeError:
            log.error("Incorrect input file format detected. (Check for invalid key-value pairs.)")
            raise RuntimeError from None
    else:
        log.error(f"{input_file} does not exist.")
        raise FileNotFoundError(f"{input_file} does not exist.")
