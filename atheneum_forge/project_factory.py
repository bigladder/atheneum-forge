# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

import dataclasses
import filecmp
import logging
import re
import shutil
from pathlib import Path

import tomli_w
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .engine import config as forge_config
from .engine import files, merge, registry, render, steps
from .engine.errors import (
    ConfigurationExistsError,
    ConfigurationInvalidError,
    ForgeError,
    ProjectNotFoundError,
)
from .engine.file_types import file_type_for
from .engine.manifest import FileDirective

FORGE_CONFIG = "forge.toml"
BACKUP_DIR = Path(".forge") / "backup"


logger = logging.getLogger("forge")


class GeneratedProject:
    """Generates and updates a project from one layer's manifest and the project's forge.toml configuration.

    Raises:
        UnknownLayerError: the layer is not in the registry
        ProjectNotFoundError: no project name is given and the project has no configuration
        ConfigurationExistsError: a project name is given, the configuration exists, and force is False
        ConfigurationInvalidError: the configuration does not match the layer's parameters
    """

    def __init__(self, project_path: Path, layer: str, project_name: str = "", force: bool = False):
        """Set up project locations and data dictionaries.

        With a project name, create the configuration for the layer; without one, read the existing configuration.
        """
        self.layer = layer
        self.source_data_dir = registry.layer_directory(layer)
        self.manifest = registry.layer_manifest(layer)
        self.target_dir = Path(project_path).resolve()
        self.target_dir.mkdir(parents=True, exist_ok=True)
        self.do_not_update: set[Path] = set()

        configuration_file = self.target_dir / FORGE_CONFIG

        # Set up the template environment with all the possible template-containing folders
        template_files = [
            f
            for f in files.collect_source_files(self.source_data_dir, self.target_dir, self.manifest.files)
            if f.template
        ]
        template_directories = [Path(__file__).parent] + [template.from_path.parent for template in template_files]
        self.environment = Environment(
            loader=FileSystemLoader(template_directories, encoding="utf-8"),
            keep_trailing_newline=True,
            undefined=StrictUndefined,
        )

        if not project_name:  # Assume configuration toml exists, find name there
            if not configuration_file.exists():
                raise ProjectNotFoundError(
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
            raise ConfigurationExistsError(f"{configuration_file} already exists. Use --force to overwrite it.")

    @classmethod
    def open(cls, project_path: Path) -> "GeneratedProject":
        """Open an existing project with the layer named by project_type in its configuration."""
        configuration_file = Path(project_path) / FORGE_CONFIG
        if not configuration_file.is_file():
            raise ProjectNotFoundError(f"No forge configuration exists at {configuration_file}.")
        try:
            layer = forge_config.read_toml(configuration_file).get("project_type")
        except RuntimeError as err:
            raise ConfigurationInvalidError(f"{configuration_file} is not valid TOML.") from err
        if not isinstance(layer, str):
            raise ConfigurationInvalidError(f"{configuration_file} does not name its project_type.")
        return cls(project_path, layer)

    def _check_directories(self, project_path: Path) -> None:
        """Ensure that the target (project) directory and config file exist.

        Raises:
            ProjectNotFoundError: the directory or the config file does not exist
        """
        configuration_file = project_path / FORGE_CONFIG
        self.target_dir = configuration_file.parent

        if not self.target_dir.exists():
            raise ProjectNotFoundError(f"Project directory {self.target_dir} does not exist.")
        if not configuration_file.exists():
            raise ProjectNotFoundError(f"Config file {configuration_file} does not exist.")
        if not configuration_file.is_file():
            raise ProjectNotFoundError(f"Config {configuration_file} is not a file.")

    def _load_configuration(self, configuration_file: Path) -> None:
        """Read the configuration file and complete it with manifest defaults and parameters derived from the tree."""
        try:
            self.configuration = forge_config.merge_defaults_into_config(
                forge_config.read_toml(configuration_file),
                self.manifest.parameters,
                files.list_files_in(self.target_dir),
            )
        except (TypeError, RuntimeError, FileNotFoundError) as err:
            raise ConfigurationInvalidError(f"Error while processing {configuration_file}: {err}") from err

    def _wanted(self, directives: list[FileDirective]) -> list[FileDirective]:
        """Return the directives whose condition parameter, if any, is true in the configuration,
        with the parameter references in their target paths replaced by configured values."""
        return [
            dataclasses.replace(d, to=self.environment.from_string(d.to).render(self.configuration))
            for d in directives
            if d.condition is None or self.configuration[d.condition]
        ]

    def _generate_files(self, directives: list[FileDirective], dry_run: bool) -> list[str]:
        """Generate the files of the wanted directives, rendering templates and copying other files."""
        result: list[str] = []
        for f in files.collect_source_files(self.source_data_dir, self.target_dir, self._wanted(directives)):
            if f.to_path.resolve() in self.do_not_update:
                logger.info(f"{f.to_path} ignored as per configuration instructions.")
                continue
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
                    file_type_for(f.from_path).strategy,
                    self.configuration if f.template else None,
                    f.mode,
                    dry_run,
                )
            )
        return result

    def _replace_managed_file(self, to_path: Path, contents: str) -> bool:
        """Overwrite a managed file with contents, first backing up its differing content; return whether it changed."""
        if render.read_text(to_path) == contents:
            return False
        backup = self.target_dir / BACKUP_DIR / to_path.relative_to(self.target_dir)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(to_path, backup)
        with open(to_path, "w", encoding="utf-8") as managed_file:
            managed_file.write(contents)
        logger.warning(f"Replaced managed file {to_path}; its previous content is in {backup}.")
        return True

    def _process_single_file(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
        self,
        from_path: Path,
        to_path: Path,
        copyright_text: str,
        strategy: str,
        config: dict | None,
        mode: str,
        dry_run: bool,
    ) -> str:
        """Process a single file from from_path to to_path: copy, update, render, or skip.

        Args:
            from_path (Path): path to a file to reference from
            to_path (Path): path to a file to generate/update
            copyright_text (str):
            stragety (str):
            config (dict | None): dict of parameters or None. If a dict, treat from_path as template.
            mode (str): managed files are overwritten, merge files are merged, onetime files are only created
            dry_run (bool): if True, do a dry run. Don't actually update/generate.

        Returns:
            str: One-line processing status of the file
        """
        prefix = None
        width = 20
        if mode == "onetime" and to_path.exists():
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
                elif mode == "managed":
                    replaced = self._replace_managed_file(
                        to_path, render.with_copyright(render.read_text(from_path), copyright_text)
                    )
                    prefix = f"{'REPLACE' if replaced else 'UP-TO-DATE(file)':<{width}}: "
                elif not filecmp.cmp(from_path, to_path):  # OUT OF DATE
                    merge.write_precursors_and_updated_file(strategy, from_path, to_path)
                    prefix = f"{'UPDATE':<{width}}: "
                else:
                    prefix = f"{'UP-TO-DATE(file)':<{width}}: "
            else:  # If you give this function a config, it's because it contains template params
                out = copyright_text + self.environment.get_template(from_path.name).render(config)
                if not to_path.parent.exists():
                    to_path.parent.mkdir(parents=True, exist_ok=True)
                if to_path.exists() and mode == "managed":
                    replaced = self._replace_managed_file(to_path, out)
                    prefix = f"{'REPLACE' if replaced else 'UP-TO-DATE(file)':<{width}}: "
                elif to_path.exists():
                    try:  # noqa: PLW0717
                        with open(to_path, "r", encoding="utf-8") as existing:  # TODO:  possible for 'existing'
                            if existing.read() == out:
                                prefix = f"{'UP-TO-DATE(file)':<{width}}: "
                            else:  # OUT OF DATE
                                merge.write_precursors_and_updated_file(strategy, from_path, to_path, out)
                                prefix = f"{'UPDATE':<{width}}: "
                    except UnicodeDecodeError as u:
                        raise ForgeError(f"{u} while updating file {to_path}.") from u
                else:  # File didn't exist, create (render)
                    with open(to_path, "w", encoding="utf-8") as fid:
                        fid.write(out)
                    prefix = f"{'RENDER':<{width}}: "
        elif config is None:
            prefix = f"{'DRY-RUN(copy)':<{width}}: "
        else:
            prefix = f"{'DRY-RUN(render)':<{width}}: "
        return f"{prefix}{to_path}"

    def step_commands(self, options: set[str], initializing: bool = True) -> list:
        """Return the commands of the manifest's steps that options enable and that run now."""
        return steps.step_commands(self.manifest.steps, self.target_dir, self.configuration, options, initializing)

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

    def generate(self, project_path: Path, dry_run: bool = False) -> list[str]:
        """Generate or update the project's files and return one status line per file."""
        self._check_directories(project_path)
        return self._generate_files(self.manifest.files, dry_run)
