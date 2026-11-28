# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

import dataclasses
import filecmp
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
from .engine.results import FileResult, FileStatus

FORGE_CONFIG = "forge.toml"
BACKUP_DIR = Path(".forge") / "backup"


class Project:
    """A project and the layer that generates it: the project's location, its completed forge.toml configuration,
    and the layer's manifest and templates. Make one with Project.create or Project.open.
    """

    def __init__(self, project_path: Path, layer: str):
        """Set up the layer and template environment for the project at project_path, without its configuration.

        Raises:
            UnknownLayerError: the layer is not in the registry
        """
        self.layer = layer
        self.source_data_dir = registry.layer_directory(layer)
        self.manifest = registry.layer_manifest(layer)
        self.target_dir = Path(project_path).resolve()
        self.configuration: dict = {}
        self.do_not_update: set[Path] = set()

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

    @property
    def configuration_file(self) -> Path:
        return self.target_dir / FORGE_CONFIG

    @classmethod
    def create(cls, project_path: Path, layer: str, project_name: str, force: bool = False) -> "Project":
        """Write a new configuration for the layer in project_path, creating the directory if needed.

        Raises:
            UnknownLayerError: the layer is not in the registry
            ConfigurationExistsError: the configuration exists and force is False
        """
        project = cls(project_path, layer)
        if project.configuration_file.exists() and not force:
            raise ConfigurationExistsError(f"{project.configuration_file} already exists. Use --force to overwrite it.")
        project.target_dir.mkdir(parents=True, exist_ok=True)
        config_str = forge_config.create_config_toml(
            {"template-parameters": project.manifest.parameters, "deps": project.manifest.deps}, project_name
        )
        with open(project.configuration_file, "w", encoding="utf-8") as fid:
            fid.write(config_str)
        project._load_configuration()
        return project

    @classmethod
    def open(cls, project_path: Path) -> "Project":
        """Open an existing project with the layer named by project_type in its configuration.

        Raises:
            ProjectNotFoundError: the project has no configuration
            ConfigurationInvalidError: the configuration does not match the layer's parameters
            UnknownLayerError: project_type names no layer in the registry
        """
        configuration_file = Path(project_path) / FORGE_CONFIG
        if not configuration_file.is_file():
            raise ProjectNotFoundError(f"No forge configuration exists at {configuration_file}.")
        try:
            layer = forge_config.read_toml(configuration_file).get("project_type")
        except RuntimeError as err:
            raise ConfigurationInvalidError(f"{configuration_file} is not valid TOML.") from err
        if not isinstance(layer, str):
            raise ConfigurationInvalidError(f"{configuration_file} does not name its project_type.")
        project = cls(project_path, layer)
        project._load_configuration()
        return project

    def _check_directories(self) -> None:
        """Ensure that the target (project) directory and config file exist.

        Raises:
            ProjectNotFoundError: the directory or the config file does not exist
        """
        if not self.target_dir.exists():
            raise ProjectNotFoundError(f"Project directory {self.target_dir} does not exist.")
        if not self.configuration_file.is_file():
            raise ProjectNotFoundError(f"Config file {self.configuration_file} does not exist.")

    def _load_configuration(self) -> None:
        """Read the configuration file and complete it with manifest defaults and parameters derived from the tree."""
        configuration_file = self.configuration_file
        try:
            self.configuration = forge_config.merge_defaults_into_config(
                forge_config.read_toml(configuration_file),
                self.manifest.parameters,
                files.list_files_in(self.target_dir),
            )
        except (TypeError, RuntimeError, FileNotFoundError) as err:
            raise ConfigurationInvalidError(f"Error while processing {configuration_file}: {err}") from err
        self.do_not_update = {(self.target_dir / skipped).resolve() for skipped in self.configuration.get("skip", [])}

    def _wanted(self, directives: list[FileDirective]) -> list[FileDirective]:
        """Return the directives whose condition parameter, if any, is true in the configuration,
        with the parameter references in their target paths replaced by configured values."""
        return [
            dataclasses.replace(d, to=self.environment.from_string(d.to).render(self.configuration))
            for d in directives
            if d.condition is None or self.configuration[d.condition]
        ]

    def _generate_files(self, directives: list[FileDirective], dry_run: bool) -> list[FileResult]:
        """Generate the files of the wanted directives, rendering templates and copying other files."""
        result: list[FileResult] = []
        for f in files.collect_source_files(self.source_data_dir, self.target_dir, self._wanted(directives)):
            if f.to_path.resolve() in self.do_not_update:
                result.append(FileResult(FileStatus.SKIPPED_BY_CONFIG, f.to_path))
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

    def _replace_managed_file(self, to_path: Path, contents: str) -> FileResult:
        """Overwrite a managed file with contents, first backing up its differing content."""
        if render.read_text(to_path) == contents:
            return FileResult(FileStatus.UP_TO_DATE, to_path)
        backup = self.target_dir / BACKUP_DIR / to_path.relative_to(self.target_dir)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(to_path, backup)
        with open(to_path, "w", encoding="utf-8") as managed_file:
            managed_file.write(contents)
        return FileResult(FileStatus.REPLACE, to_path, f"previous content is in {backup}")

    def _process_single_file(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
        self,
        from_path: Path,
        to_path: Path,
        copyright_text: str,
        strategy: str,
        config: dict | None,
        mode: str,
        dry_run: bool,
    ) -> FileResult:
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
            FileResult: the status of the file
        """
        if mode == "onetime" and to_path.exists():
            return FileResult(FileStatus.SKIPPED_ONETIME, to_path)
        if not dry_run:  # noqa: PLR1702 too-many-nested-blocks
            if not from_path.exists():
                status = FileStatus.SKIPPED_NO_SOURCE
            elif from_path.is_dir():
                if not to_path.exists():
                    # Only create directory; don't populate it
                    to_path.mkdir(parents=True)
                    status = FileStatus.MAKE_DIR
                else:
                    status = FileStatus.UP_TO_DATE_DIR
            elif config is None:
                if not to_path.exists():
                    if not to_path.parent.exists():
                        to_path.parent.mkdir(parents=True)
                    # This is always a wholesale COPY, not update/merge.
                    shutil.copyfile(from_path, to_path)
                    render.prepend_copyright_to_copy(to_path, copyright_text)
                    status = FileStatus.COPY
                elif mode == "managed":
                    return self._replace_managed_file(
                        to_path, render.with_copyright(render.read_text(from_path), copyright_text)
                    )
                elif not filecmp.cmp(from_path, to_path):  # OUT OF DATE
                    merge.write_precursors_and_updated_file(strategy, from_path, to_path)
                    status = FileStatus.UPDATE
                else:
                    status = FileStatus.UP_TO_DATE
            else:  # If you give this function a config, it's because it contains template params
                out = copyright_text + self.environment.get_template(from_path.name).render(config)
                if not to_path.parent.exists():
                    to_path.parent.mkdir(parents=True, exist_ok=True)
                if to_path.exists() and mode == "managed":
                    return self._replace_managed_file(to_path, out)
                elif to_path.exists():
                    try:  # noqa: PLW0717
                        with open(to_path, "r", encoding="utf-8") as existing:  # TODO:  possible for 'existing'
                            if existing.read() == out:
                                status = FileStatus.UP_TO_DATE
                            else:  # OUT OF DATE
                                merge.write_precursors_and_updated_file(strategy, from_path, to_path, out)
                                status = FileStatus.UPDATE
                    except UnicodeDecodeError as u:
                        raise ForgeError(f"{u} while updating file {to_path}.") from u
                else:  # File didn't exist, create (render)
                    with open(to_path, "w", encoding="utf-8") as fid:
                        fid.write(out)
                    status = FileStatus.RENDER
        elif config is None:
            status = FileStatus.DRY_RUN_COPY
        else:
            status = FileStatus.DRY_RUN_RENDER
        return FileResult(status, to_path)

    def step_commands(self, options: set[str], initializing: bool = True) -> list:
        """Return the commands of the manifest's steps that options enable and that run now."""
        return steps.step_commands(self.manifest.steps, self.target_dir, self.configuration, options, initializing)

    def _toml_value(self, parameter: str, value: str) -> str:
        """Format a requested value as TOML, converting it to the parameter's declared integer or boolean type.

        Raises:
            ConfigurationInvalidError: the value is not an integer or a boolean where the parameter requires one
        """
        data_type = str(self.manifest.parameters[parameter].get("type", "str"))
        typed_value: str | int | bool = value
        if data_type.startswith("int"):
            try:
                typed_value = int(value)
            except ValueError as err:
                raise ConfigurationInvalidError(f"{parameter} must be an integer, not {value!r}.") from err
        elif data_type == "bool":
            if value.strip().lower() not in {"true", "false"}:
                raise ConfigurationInvalidError(f"{parameter} must be true or false, not {value!r}.")
            typed_value = value.strip().lower() == "true"
        return tomli_w.dumps({parameter: typed_value}).split("=", 1)[1].strip()

    def edit_config(self, edits: dict[str, str]) -> None:
        """Set parameters in the configuration file, then reload the configuration.

        A parameter line, commented out or not, is replaced; a parameter without a line is added before the first
        table. The file is restored if the edited configuration does not load.

        Raises:
            ConfigurationInvalidError: an edit names a parameter that the layer does not let users set, or gives a
                value that does not fit the parameter
            ProjectNotFoundError: the configuration file does not exist
        """
        settable = sorted(name for name, table in self.manifest.parameters.items() if not table.get("private"))
        unknown = sorted(set(edits) - set(settable))
        if unknown:
            raise ConfigurationInvalidError(f"Cannot set {unknown}; the settable parameters are {settable}.")
        new_lines = {
            parameter: f"{parameter} = {self._toml_value(parameter, value)}\n" for parameter, value in edits.items()
        }
        forge_config_file = self.configuration_file
        if not forge_config_file.is_file():
            raise ProjectNotFoundError(f"No configuration file at {forge_config_file}.")

        original = forge_config_file.read_text(encoding="utf-8")
        lines = original.splitlines(keepends=True)
        first_table = next((n for n, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
        edited: list[str] = []
        for n, line in enumerate(lines):
            if n == first_table:
                edited.extend(new_lines.values())
                new_lines.clear()
            config_line = re.match(r"(# )?(?P<parameter>\S*) = ", line)
            parameter = config_line.group("parameter") if config_line and n < first_table else ""
            edited.append(new_lines.pop(parameter) if parameter in new_lines else line)
        if edited and not edited[-1].endswith("\n"):
            edited[-1] += "\n"
        edited.extend(new_lines.values())
        forge_config_file.write_text("".join(edited), encoding="utf-8")
        try:
            self._load_configuration()
        except ConfigurationInvalidError:
            forge_config_file.write_text(original, encoding="utf-8")
            self._load_configuration()
            raise

    def generate(self, dry_run: bool = False) -> list[FileResult]:
        """Generate or update the project's files and return the result for each file."""
        self._check_directories()
        return self._generate_files(self.manifest.files, dry_run)
