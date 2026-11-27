# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

import sys

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

import filecmp
import logging
import os
import re
import shutil
from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path
from subprocess import CalledProcessError

import tomli_w
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .engine import config as forge_config
from .engine import files, merge, render, steps
from .engine.manifest import FileDirective, load_manifest

THIS_DIR = Path(__file__).resolve().parent
DATA_DIR = (THIS_DIR / "languages").resolve()
FORGE_CONFIG = "forge.toml"


logger = logging.getLogger("forge")


def underscore(name):
    return re.sub(r"[-_.]+", "_", name).lower()


class ProjectType(str, Enum):
    none = "none"
    cpp = "cpp"
    python = "python"


class GeneratedProject(ABC):
    """_summary_

    Args:
        ABC (_type_): _description_

    Raises:
        RuntimeError: _description_
        FileNotFoundError: _description_
        FileNotFoundError: _description_
        FileNotFoundError: _description_
        RuntimeError: _description_
    """

    @staticmethod
    def get_project_type(project_path: Path) -> ProjectType:
        try:
            config_toml = forge_config.read_toml(project_path / FORGE_CONFIG)
        except FileNotFoundError:
            return ProjectType.none
        project_type = config_toml["project_type"]
        for type in ProjectType:
            if type.value == project_type:
                return type
        return ProjectType.none

    @property
    @abstractmethod
    def source_data_dir(self) -> Path:
        """The source data has varied values, but common usage"""
        pass

    @source_data_dir.setter
    def source_data_dir(self, source_path: Path) -> None:
        self.source_data_dir = source_path

    def __init__(self, project_path: Path, project_name: str = "", force: bool = False):
        """Set up project locations and data dictionaries"""
        self.target_dir = Path(project_path).resolve()
        self.target_dir.mkdir(parents=True, exist_ok=True)

        path_manifest = self.source_data_dir / "manifest.toml"
        self.manifest = load_manifest(path_manifest)
        self.do_not_update: set[Path] = set()

        configuration_file = self.target_dir / FORGE_CONFIG

        # Set up the template environment with all the possible template-containing folders
        template_files = files.collect_source_files(self.source_data_dir, self.target_dir, self.manifest.template)
        template_directories = [Path(__file__).parent] + [template.from_path.parent for template in template_files]
        self.environment = Environment(
            loader=FileSystemLoader(template_directories, encoding="utf-8"),
            keep_trailing_newline=True,
            undefined=StrictUndefined,
        )

        if not project_name:  # Assume configuration toml exists, find name there
            if not configuration_file.exists():
                raise FileNotFoundError(
                    f"No project name given and no existing configuration exists at path {project_path}"
                )
            else:
                self._load_configuration(configuration_file)
                self.do_not_update = set(
                    [
                        Path(self.target_dir, exclude_file).resolve()
                        for exclude_file in self.configuration.get("skip", [])
                    ]
                )
        elif not configuration_file.exists() or force:  # Create or overwrite existing configuration
            config_str = forge_config.create_config_toml(
                {"template-parameters": self.manifest.parameters, "deps": self.manifest.deps}, project_name
            )
            with open(configuration_file, "w", encoding="utf-8") as fid:
                fid.write(config_str)
            self._load_configuration(configuration_file)
        else:
            logger.info(f'{configuration_file}" already exists. Use [red]--force[/red] to overwrite.')
            raise RuntimeError(f'{configuration_file}" already exists. Use --force to overwrite.')

    def _check_directories(self, project_path: Path) -> None:
        """Ensure that the target (project) directory and config file exist, then collect configuration information.

        Args:
            config_path (Path): _description_

        Raises:
            FileNotFoundError: _description_
            RuntimeError: _description_

        Returns:
            _type_: _description_
        """
        configuration_file = project_path / FORGE_CONFIG
        self.target_dir = configuration_file.parent

        if not self.target_dir.exists():
            raise FileNotFoundError("Project directory does not exist.")
        if not configuration_file.exists():
            raise FileNotFoundError(f'Config file "{configuration_file}" doesn\'t exist.')
        if not configuration_file.is_file():
            raise FileNotFoundError(f'Config "{configuration_file}" is not a file.')

    def _load_configuration(self, configuration_file: Path) -> None:
        """Read the configuration file and complete it with manifest defaults and parameters derived from the tree."""
        try:
            self.configuration = forge_config.merge_defaults_into_config(
                forge_config.read_toml(configuration_file),
                self.manifest.parameters,
                files.list_files_in(self.target_dir),
            )
        except (TypeError, RuntimeError, FileNotFoundError) as err:
            raise RuntimeError(f"Error while processing {configuration_file}: {err}") from err

    def _wanted(self, directives: list[FileDirective]) -> list[FileDirective]:
        """Return the directives whose condition parameter, if any, is true in the configuration."""
        return [d for d in directives if d.condition is None or self.configuration[d.condition]]

    def _update_strategy(self, from_path: Path) -> str:
        """Return the merge strategy for a source file, chosen by its last suffix listed in update-strategies."""
        strategies = self.manifest.update_strategies
        for suffix in reversed(from_path.suffixes):
            if suffix.lstrip(".") in strategies:
                return strategies[suffix.lstrip(".")]
        return strategies.get("", "text")

    def _process_single_file(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
        self,
        from_path: Path,
        to_path: Path,
        copyright_text: str,
        strategy: str,
        config: dict | None,
        onetime: bool,
        dry_run: bool,
    ) -> str:
        """Process a single file from from_path to to_path: copy, update, render, or skip.

        Args:
            from_path (Path): path to a file to reference from
            to_path (Path): path to a file to generate/update
            copyright_text (str):
            stragety (str):
            config (dict | None): dict of parameters or None. If a dict, treat from_path as template.
            onetime (bool): if True do not regenerate if to_path exists
            dry_run (bool): if True, do a dry run. Don't actually update/generate.

        Returns:
            str: One-line processing status of the file
        """
        prefix = None
        width = 20
        if onetime and to_path.exists():
            prefix = f"{'SKIPPED (one-time)':<{width}}: "
            return f"{prefix}{to_path}"
        if not dry_run:  # noqa: PLR1702 too-many-nested-blocks
            if not from_path.exists():
                prefix = f"{'SKIPPED (no source file)':<{width}}: "
            elif from_path.is_dir():
                if not to_path.exists():
                    # Only create directory; don't populate it
                    to_path.mkdir(parents=True)
                    prefix = f"{'MAKE DIR':<{width}}: "
                else:
                    prefix = f"{'UP-TO-DATE(dir)':<{width}}: "
            elif config is None:
                if not to_path.exists():
                    if not to_path.parent.exists():
                        to_path.parent.mkdir(parents=True)
                    # This is always a wholesale COPY, not update/merge.
                    shutil.copyfile(from_path, to_path)
                    render.prepend_copyright_to_copy(to_path, copyright_text)
                    prefix = f"{'COPY':<{width}}: "
                elif not filecmp.cmp(from_path, to_path):  # OUT OF DATE
                    merge.write_precursors_and_updated_file(strategy, from_path, to_path)
                    prefix = f"{'UPDATE':<{width}}: "
                else:
                    prefix = f"{'UP-TO-DATE(file)':<{width}}: "
            else:  # If you give this function a config, it's because it contains template params
                out = copyright_text + self.environment.get_template(from_path.name).render(config)
                if not to_path.parent.exists():
                    to_path.parent.mkdir(parents=True, exist_ok=True)
                if to_path.exists():
                    try:  # noqa: PLW0717
                        with open(to_path, "r", encoding="utf-8") as existing:  # TODO:  possible for 'existing'
                            if existing.read() == out:
                                prefix = f"{'UP-TO-DATE(file)':<{width}}: "
                            else:  # OUT OF DATE
                                merge.write_precursors_and_updated_file(strategy, from_path, to_path, out)
                                prefix = f"{'UPDATE':<{width}}: "
                    except UnicodeDecodeError as u:
                        raise RuntimeError(f"{u} while updating file {to_path}. ")
                else:  # File didn't exist, create (render)
                    with open(to_path, "w", encoding="utf-8") as fid:
                        fid.write(out)
                    prefix = f"{'RENDER':<{width}}: "
        elif config is None:
            prefix = f"{'DRY-RUN(copy)':<{width}}: "
        else:
            prefix = f"{'DRY-RUN(render)':<{width}}: "
        return f"{prefix}{to_path}"

    def _is_git_repo(self) -> bool:
        cmd = [
            {
                "dir": Path(self.target_dir),
                "cmds": [
                    "git rev-parse --show-toplevel",
                ],
            }
        ]

        try:
            toplevel = steps.run_commands(cmd)[0]
            logger.debug("_is_git_repo: toplevel: %s", toplevel)
            logger.debug("_is_git_repo: os.getcwd(): %s", os.getcwd())
            # git emits a trailing newline and forward-slash paths; normalize before comparing.
            return Path(toplevel.strip()) == Path(os.getcwd())
        except CalledProcessError:
            return False

    def init_git_repo(self) -> list:
        """
        Return the list of commands required to initialize a git repo. See setup_vendor for structure.
        """
        return (
            [
                {
                    "dir": Path(self.target_dir),
                    "cmds": ["git init --initial-branch=main", "git add .", 'git commit -m "Initial commit"'],
                }
            ]
            if not self._is_git_repo()
            else []
        )

    def _toml_value(self, parameter: str, value: str) -> str:
        """Format a requested value as TOML, converting it to the parameter's declared integer or boolean type."""
        data_type = str(self.manifest.parameters[parameter].get("type", "str"))
        typed_value: str | int | bool = value
        if data_type.startswith("int"):
            typed_value = int(value)
        elif data_type == "bool":
            typed_value = value.strip().lower() in {"true", "1", "yes", "on"}
        return tomli_w.dumps({parameter: typed_value}).split("=", 1)[1].strip()

    def edit_forge_config(self, edits: dict[str, str]) -> None:
        """
        Allow programmatic changes to the project configuration file, to take effect before project generation.
        """
        configuration_changes: dict[str, str] = {}
        for key, value in edits.items():
            if key in self.manifest.parameters and not self.manifest.parameters[key].get("private"):
                configuration_changes[key] = value
            else:
                logger.info("Values may be assigned to the following items:")
                logger.info(list(self.manifest.parameters.keys()))
        forge_config_file: Path = self.target_dir / FORGE_CONFIG
        if not forge_config_file.is_file():
            logger.info(f"No configuration file at {forge_config_file}; nothing to edit.")
            return

        with open(forge_config_file, "r", encoding="utf-8") as config_file:
            lines = config_file.readlines()
        with open(forge_config_file, "w", encoding="utf-8") as edited:
            for line in lines:
                config_line = re.match(r"(# )?(?P<parameter>\S*) = ", line)
                parameter = config_line.group("parameter") if config_line else ""
                if parameter in configuration_changes:
                    edited.write(f"{parameter} = {self._toml_value(parameter, configuration_changes[parameter])}\n")
                else:
                    edited.write(line)
        self._load_configuration(forge_config_file)

    @abstractmethod
    def init_pre_commit(self) -> list:
        """
        Return the list of commands required to initialize the pre-commit tool.
        """
        pass

    @abstractmethod
    def init_submodules(self) -> list:
        """Return the commands to initialize git submodules."""
        pass

    @abstractmethod
    def generate(self, project_path: Path, dry_run: bool) -> list[str]:
        pass


class GeneratedCPP(GeneratedProject):
    """Generator methods for cpp project"""

    @property
    def source_data_dir(self) -> Path:
        return DATA_DIR / "cpp"

    @source_data_dir.setter
    def source_data_dir(self, source_path: Path) -> None:
        self.source_data_dir = source_path

    def __init__(self, project_path: Path, project_name: str = "", force: bool = False):
        """_summary_"""
        if not self.source_data_dir.exists():
            raise FileNotFoundError(f"Cannot find atheneum_forge source directory {self.source_data_dir}.")

        super().__init__(project_path, project_name, force)

    def generate(self, project_path: Path, dry_run: bool = False) -> list[str]:
        """_summary_"""
        result: list[str] = []
        self._check_directories(project_path)
        for f in files.collect_source_files(
            self.source_data_dir, self.target_dir, self._wanted(self.manifest.template)
        ):
            if f.to_path.resolve() not in self.do_not_update:
                update_type = self._update_strategy(f.from_path)
                copyright_text = (
                    render.render_copyright_string(self.environment, self.configuration, f.to_path)
                    if f.add_owner_copyright
                    else ""
                )
                result.append(
                    self._process_single_file(
                        f.from_path, f.to_path, copyright_text, update_type, self.configuration, f.onetime, dry_run
                    )
                )
            else:
                logger.info(f"{f.to_path} ignored as per configuration instructions.")
        for f in files.collect_source_files(self.source_data_dir, self.target_dir, self._wanted(self.manifest.static)):
            if f.to_path.resolve() not in self.do_not_update:
                copyright_text = (
                    render.render_copyright_string(self.environment, self.configuration, f.to_path)
                    if f.add_owner_copyright
                    else ""
                )
                result.append(
                    self._process_single_file(
                        f.from_path,
                        f.to_path,
                        copyright_text,
                        self._update_strategy(f.from_path),
                        None,
                        f.onetime,
                        dry_run,
                    )
                )
            else:
                logger.info(f"{f.to_path} ignored as per configuration instructions.")

        return result

    @override
    def init_pre_commit(self) -> list:
        """
        Return the list of commands required to initialize the pre-commit tool.
        """
        return [
            # {
            #     "dir": Path(self.target_dir),
            #     "cmds": [
            #         "uvx pre-commit install",
            #     ],
            # }
        ]

    @override
    def init_submodules(self) -> list:
        """Return the commands to initialize git submodules."""
        return steps.setup_vendor(self.configuration, self.target_dir)


class GeneratedPython(GeneratedProject):
    @property
    def source_data_dir(self) -> Path:
        return DATA_DIR / "python"

    @source_data_dir.setter
    def source_data_dir(self, source_path: Path) -> None:
        self.source_data_dir = source_path

    def __init__(self, project_path: Path, project_name: str = "", force: bool = False):
        """_summary_

        Args:
            project_path (Path): _description_
            project_name (str): _description_

        """
        if not self.source_data_dir.exists():
            raise FileNotFoundError(f"Cannot find atheneum_forge source directory {self.source_data_dir}.")

        super().__init__(project_path, project_name, force)

    @override
    def _load_configuration(self, configuration_file: Path) -> None:
        """Load the configuration and derive the package name from the project name."""
        super()._load_configuration(configuration_file)
        self.configuration["package_name"] = underscore(self.configuration["project_name"])

    def generate(self, project_path: Path, dry_run: bool = False) -> list[str]:
        """_summary_"""
        result: list[str] = []
        self._check_directories(project_path)
        # Generate a package folder with the same name as the project
        for f in files.collect_source_files(
            self.source_data_dir,
            self.target_dir,
            [FileDirective(source="", to=underscore(self.configuration["project_name"]))],
        ):
            result.append(
                self._process_single_file(
                    f.from_path,
                    f.to_path,
                    "",
                    self._update_strategy(f.from_path),
                    None,
                    f.onetime,
                    dry_run,
                )
            )
        # TODO: Add __init__.py under project directory
        for f in files.collect_source_files(self.source_data_dir, self.target_dir, self._wanted(self.manifest.static)):
            if f.to_path.resolve() not in self.do_not_update:
                copyright_text = (
                    render.render_copyright_string(self.environment, self.configuration, f.to_path)
                    if f.add_owner_copyright
                    else ""
                )
                result.append(
                    self._process_single_file(
                        f.from_path,
                        f.to_path,
                        copyright_text,
                        self._update_strategy(f.from_path),
                        None,
                        f.onetime,
                        dry_run,
                    )
                )
        for f in files.collect_source_files(
            self.source_data_dir, self.target_dir, self._wanted(self.manifest.template)
        ):
            if f.to_path.resolve() not in self.do_not_update:
                copyright_text = (
                    render.render_copyright_string(self.environment, self.configuration, f.to_path)
                    if f.add_owner_copyright
                    else ""
                )
                result.append(
                    self._process_single_file(
                        f.from_path,
                        f.to_path,
                        copyright_text,
                        self._update_strategy(f.from_path),
                        self.configuration,
                        f.onetime,
                        dry_run,
                    )
                )
        return result

    @override
    def init_pre_commit(self) -> list:
        """
        Return the list of commands required to initialize the pre-commit tool.
        """
        return [
            {
                "dir": Path(self.target_dir),
                "cmds": [
                    "uv run pre-commit install",  # uv run syncs the venv first, so pre-commit gets installed
                ],
            }
        ]

    @override
    def init_submodules(self) -> list:
        return []
