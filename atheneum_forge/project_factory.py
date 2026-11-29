# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

import dataclasses
import re
from pathlib import Path

import tomli_w
from jinja2 import ChoiceLoader, Environment, FileSystemLoader, PrefixLoader, StrictUndefined

from .engine import config as forge_config
from .engine import files, merge, registry, render, steps
from .engine.compose import combine
from .engine.errors import (
    ConfigurationExistsError,
    ConfigurationInvalidError,
    ProjectNotFoundError,
    UnknownLayerError,
)
from .engine.file_types import file_type_for
from .engine.files import ProjectFile
from .engine.manifest import FileDirective
from .engine.plan import PlannedFile, apply_plan
from .engine.record import (
    RECORD_FILE,
    Record,
    RecordedFile,
    content_hash,
    forge_version,
    read_record,
    write_record,
)
from .engine.results import FileResult, FileStatus

FORGE_CONFIG = "forge.toml"
BACKUP_DIR = Path(".forge") / "backup"


def configured_layers(data: dict, configuration_file: Path) -> list[str]:
    """Return the layers that a configuration names: its layers list, or its project_type alone.

    Raises:
        ConfigurationInvalidError: the configuration sets both, or names its layers with something other than names
    """
    if "layers" in data and "project_type" in data:
        raise ConfigurationInvalidError(
            f"{configuration_file} sets both project_type and layers. Remove project_type; "
            "the first of the layers is the project type."
        )
    layers = data.get("layers", [data.get("project_type")])
    if not isinstance(layers, list) or not layers or not all(isinstance(name, str) for name in layers):
        raise ConfigurationInvalidError(
            f"{configuration_file} must name its project_type, or list its layers with the project type first."
        )
    return layers


class Project:
    """A project and the layers that generate it: the project's location, its completed forge.toml configuration,
    and the combined manifest and the templates of its layers. Make one with Project.create or Project.open.
    """

    def __init__(self, project_path: Path, layers: list[str]):
        """Set up the layers and template environment for the project at project_path, without its configuration.

        The first layer is the project type, and the others are mix-ins. A template is named by its layer's name
        and its path in the layer, such as cpp/README.md.j2.

        Raises:
            UnknownLayerError: a layer is not in the registry, or the first layer is a mix-in
            ConfigurationInvalidError: a layer after the first is not a mix-in
            ManifestError: the manifests of the layers are not valid or do not combine
        """
        self.layers = layers
        resolved = registry.resolve_layers(layers)
        mix_in = {layer.name: layer.manifest.mix_in for layer in resolved}
        if mix_in[layers[0]]:
            raise UnknownLayerError(layers[0], registry.project_types())
        types = [name for name in layers[1:] if not mix_in[name]]
        if types:
            raise ConfigurationInvalidError(
                f"Layer {types[0]!r} is a project type, not a mix-in; list the project type first, followed by mix-ins."
            )
        self.manifest = combine([layer.manifest for layer in resolved])
        self.target_dir = Path(project_path).resolve()
        self.configuration: dict = {}
        self.do_not_update: set[Path] = set()
        self.environment = Environment(
            loader=ChoiceLoader(
                [
                    FileSystemLoader(Path(__file__).parent, encoding="utf-8"),
                    PrefixLoader(
                        {layer.name: FileSystemLoader(layer.directory, encoding="utf-8") for layer in resolved}
                    ),
                ]
            ),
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
        project = cls(project_path, [layer])
        if project.configuration_file.exists() and not force:
            raise ConfigurationExistsError(f"{project.configuration_file} already exists. Use --force to overwrite it.")
        project.target_dir.mkdir(parents=True, exist_ok=True)
        config_str = forge_config.create_config_toml(
            {"template-parameters": project.manifest.parameters, "deps": project.manifest.deps},
            project_name,
            project_type=layer,
        )
        with open(project.configuration_file, "w", encoding="utf-8") as fid:
            fid.write(config_str)
        project._load_configuration()
        return project

    @classmethod
    def open(cls, project_path: Path) -> "Project":
        """Open an existing project with the layers its configuration names.

        Raises:
            ProjectNotFoundError: the project has no configuration
            ConfigurationInvalidError: the configuration does not name its layers or does not match their parameters
            UnknownLayerError: a layer is not in the registry, or the first layer is a mix-in
        """
        configuration_file = Path(project_path) / FORGE_CONFIG
        if not configuration_file.is_file():
            raise ProjectNotFoundError(f"No forge configuration exists at {configuration_file}.")
        try:
            data = forge_config.read_toml(configuration_file)
        except RuntimeError as err:
            raise ConfigurationInvalidError(f"{configuration_file} is not valid TOML.") from err
        project = cls(project_path, configured_layers(data, configuration_file))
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

    def plan(self, record: Record | None = None) -> list[PlannedFile]:
        """Plan the action for each file of the wanted directives, without writing to the project.

        A directive that sets override replaces the files of earlier directives at the same targets.

        Given the record of the last run, the plan also lists the recorded files that are no longer generated and
        that still exist.
        """
        recorded = record.files if record else {}
        by_target: dict[Path, ProjectFile] = {}
        for directive in self._wanted(self.manifest.files):
            for f in files.collect_source_files(self.target_dir, [directive]):
                if directive.override or f.to_path not in by_target:
                    by_target[f.to_path] = f
        planned: list[PlannedFile] = []
        for f in by_target.values():
            if f.to_path.resolve() in self.do_not_update:
                planned.append(PlannedFile(FileStatus.SKIPPED_BY_CONFIG, f.to_path))
                continue
            copyright_text = (
                render.render_copyright_string(self.environment, self.configuration, f.to_path)
                if f.add_owner_copyright
                else ""
            )
            planned.append(self._plan_single_file(f, copyright_text, recorded.get(self._relative(f.to_path))))
        generated_paths = {self._relative(p.path) for p in planned}
        for name in sorted(set(recorded) - generated_paths):
            if (self.target_dir / name).is_file():
                planned.append(PlannedFile(FileStatus.NOT_GENERATED, self.target_dir / name, detail="left in place"))
        return planned

    def _plan_single_file(  # noqa: PLR0911
        self, f: ProjectFile, copyright_text: str = "", recorded: RecordedFile | None = None
    ) -> PlannedFile:
        """Decide whether to create, merge, replace, or leave one file, from its mode and its existing content.

        A new file is created. An existing one-time file is left alone, and reported as outdated when its generated
        content differs from the recorded content it was created from. An existing file whose content differs from
        the generated content is replaced if it is managed, and otherwise has the generated content merged into it.
        Before a file is merged into, or a managed file that was edited since the recorded run is replaced, its
        content is kept in the backup folder.
        """
        to_path = f.to_path
        if not f.from_path.exists():
            return PlannedFile(FileStatus.SKIPPED_NO_SOURCE, to_path)
        if f.from_path.is_dir():
            return PlannedFile(FileStatus.UP_TO_DATE_DIR if to_path.exists() else FileStatus.MAKE_DIR, to_path)
        if f.template:
            generated = copyright_text + self.environment.get_template(f.template_name).render(self.configuration)
        else:
            generated = render.with_copyright(render.read_text(f.from_path), copyright_text)
        if not to_path.exists():
            return PlannedFile(FileStatus.RENDER if f.template else FileStatus.COPY, to_path, generated, generated)
        if f.mode == "onetime":
            if recorded and recorded.generated != content_hash(generated):
                return PlannedFile(
                    FileStatus.OUTDATED_ONETIME,
                    to_path,
                    generated,
                    detail="the current settings generate different content, which forge does not apply",
                )
            return PlannedFile(FileStatus.SKIPPED_ONETIME, to_path, generated)
        existing = render.read_text(to_path)
        if existing == generated:
            return PlannedFile(FileStatus.UP_TO_DATE, to_path, generated)
        backup = self.target_dir / BACKUP_DIR / to_path.relative_to(self.target_dir)
        if f.mode == "managed":
            if recorded and content_hash(existing) == recorded.written:
                return PlannedFile(FileStatus.UPDATE, to_path, generated, generated)
            edited = "edited since the last run; " if recorded else ""
            return PlannedFile(
                FileStatus.REPLACE, to_path, generated, generated, backup, f"{edited}previous content is in {backup}"
            )
        merged = merge.merged_contents(file_type_for(f.from_path).strategy, generated, to_path)
        if merged == existing:
            return PlannedFile(FileStatus.UP_TO_DATE, to_path, generated)
        return PlannedFile(FileStatus.UPDATE, to_path, generated, merged, backup, f"previous content is in {backup}")

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.target_dir).as_posix()

    def settings(self) -> dict:
        """The configuration values that users set, which the record keeps in order to report changes."""
        public = {name for name, table in self.manifest.parameters.items() if not table.get("private")}
        return {
            name: value
            for name, value in self.configuration.items()
            if (name in public or name in forge_config.UNDEFAULTED_PARAMETERS) and value is not None
        }

    def changed_settings(self) -> dict[str, tuple]:
        """Map each setting that differs from the record of the last run to its recorded and current values.

        A setting missing from either side has the value None there. A project without a record has no changes.
        """
        record = read_record(self.target_dir)
        if record is None:
            return {}
        current = self.settings()
        return {
            name: (record.settings.get(name), current.get(name))
            for name in sorted(record.settings.keys() | current.keys())
            if record.settings.get(name) != current.get(name)
        }

    def _check_identity(self, record: Record | None) -> None:
        """Ensure that the project has the name and project type of the recorded run; mix-ins may change.

        Raises:
            ConfigurationInvalidError: the project name or the project type differs from the record
        """
        if record is None:
            return
        remedy = (
            f"Restore it in {self.configuration_file}, or delete {self.target_dir / RECORD_FILE} "
            "to treat the project as new."
        )
        recorded_name = record.settings.get("project_name")
        if recorded_name is not None and recorded_name != self.configuration.get("project_name"):
            raise ConfigurationInvalidError(
                f"project_name was {recorded_name!r} at the last run and is now "
                f"{self.configuration.get('project_name')!r}; forge cannot rename a project. {remedy}"
            )
        if record.layers and record.layers[0] != self.layers[0]:
            raise ConfigurationInvalidError(
                f"The project type was {record.layers[0]!r} at the last run and is now {self.layers[0]!r}; "
                f"forge cannot change the type of a project. {remedy}"
            )

    def _record_run(self, planned: list[PlannedFile], previous: Record | None) -> None:
        """Write the record of a run that applied planned.

        Files that are skipped or no longer generated keep their recorded entries. A one-time file keeps the hash
        of the content it was created from.
        """
        old = previous.files if previous else {}
        recorded: dict[str, RecordedFile] = {}
        for p in planned:
            name = self._relative(p.path)
            if p.status in {FileStatus.NOT_GENERATED, FileStatus.SKIPPED_BY_CONFIG}:
                if name in old:
                    recorded[name] = old[name]
                continue
            if p.generated is None or not p.path.is_file():
                continue
            generated = content_hash(p.generated)
            if p.status in {FileStatus.SKIPPED_ONETIME, FileStatus.OUTDATED_ONETIME} and name in old:
                generated = old[name].generated
            recorded[name] = RecordedFile(generated, content_hash(render.read_text(p.path)))
        write_record(self.target_dir, Record(forge_version(), self.layers, self.settings(), recorded))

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
        """Plan the project's files and, unless dry_run is set, apply the plan and record the run.

        Returns the result for each file.

        Raises:
            ProjectNotFoundError: the project directory or its configuration does not exist
            ConfigurationInvalidError: the project name or project type differs from the record of the last run
        """
        self._check_directories()
        record = read_record(self.target_dir)
        self._check_identity(record)
        planned = self.plan(record)
        if dry_run:
            return [p.result() for p in planned]
        results = apply_plan(planned)
        self._record_run(planned, record)
        return results
