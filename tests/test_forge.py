"""Tests for the forge service functions in atheneum_forge.forge.

These lock in the error behavior of the service: problems the user can fix are raised as ForgeError subclasses,
while a failed step after generation is returned in the RunResult with the generated files left in place.
Configuration-only tests run no subprocess; the step tests fake run_commands to avoid touching git.
"""

from subprocess import CalledProcessError

import pytest

from atheneum_forge import forge
from atheneum_forge.engine import steps
from atheneum_forge.engine.errors import ConfigurationExistsError, ForgeError, ProjectNotFoundError, UnknownLayerError
from atheneum_forge.engine.results import FileStatus
from atheneum_forge.project_factory import Project

CPP = "cpp"


def _record_commands(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    commands: list[str] = []
    monkeypatch.setattr(steps, "run_commands", lambda batch: commands.extend(c for b in batch for c in b["cmds"]))
    return commands


# --- init -------------------------------------------------------------------


def test_init_without_layer_raises_forge_error(tmp_path):
    with pytest.raises(ForgeError):
        forge.init(tmp_path, "", "demo")


def test_init_with_unknown_layer_raises_unknown_layer_error(tmp_path):
    with pytest.raises(UnknownLayerError, match="cobol"):
        forge.init(tmp_path, "cobol", "demo")


def test_init_creates_config(tmp_path):
    project = forge.init(tmp_path, CPP, "demo")
    assert project.configuration_file.exists()
    assert project.configuration["project_name"] == "demo"


def test_init_names_project_after_directory_by_default(tmp_path):
    project = forge.init(tmp_path / "widget", CPP)
    assert project.configuration["project_name"] == "widget"


def test_init_existing_config_without_force_raises(tmp_path):
    forge.init(tmp_path, CPP, "demo")
    with pytest.raises(ConfigurationExistsError):
        forge.init(tmp_path, CPP, "demo")


def test_init_existing_config_with_force_succeeds(tmp_path):
    forge.init(tmp_path, CPP, "demo")
    forge.init(tmp_path, CPP, "demo", forge.Options(force=True))
    assert (tmp_path / "forge.toml").exists()


def test_open_project_without_config_raises(tmp_path):
    with pytest.raises(ProjectNotFoundError):
        forge.open_project(tmp_path)


# --- generate ---------------------------------------------------------------


def test_step_failure_is_returned_with_generated_files(tmp_path, monkeypatch):
    def explode(commands):
        raise CalledProcessError(1, "git init", stderr="no git\n")

    monkeypatch.setattr(steps, "run_commands", explode)
    run = forge.generate(forge.init(tmp_path, CPP, "demo"))

    assert (tmp_path / "CMakeLists.txt").exists()
    assert run.files
    assert run.step_error is not None
    assert str(run.step_error) == "'git init' failed with exit code 1: no git"


def test_dry_run_writes_nothing_and_runs_no_steps(tmp_path, monkeypatch):
    commands = _record_commands(monkeypatch)
    run = forge.generate(forge.init(tmp_path, CPP, "demo"), forge.Options(dry_run=True))

    assert [p.name for p in tmp_path.iterdir()] == ["forge.toml"]
    assert {r.status for r in run.files} >= {FileStatus.MAKE_DIR, FileStatus.COPY, FileStatus.RENDER}
    assert commands == []


def test_options_select_steps(tmp_path, monkeypatch):
    commands = _record_commands(monkeypatch)
    monkeypatch.setattr(steps, "is_git_repo", lambda target_directory: False)
    project = forge.init(tmp_path, CPP, "demo")

    forge.generate(project, forge.Options(git_init=False, submodule_init=False))
    assert commands == []

    forge.generate(project, forge.Options(git_init=False, submodule_init=True))
    assert "git init --initial-branch=main" in commands  # adding submodules needs a repository
    assert "git submodule add https://github.com/fmtlib/fmt.git vendor/fmt" in commands


# --- update -----------------------------------------------------------------


def test_update_adds_dependencies_without_initialization_steps(tmp_path, monkeypatch):
    forge.init(tmp_path, CPP, "demo")
    commands = _record_commands(monkeypatch)

    run = forge.update(Project.open(tmp_path))

    assert run.step_error is None
    assert (tmp_path / "CMakeLists.txt").exists()
    assert "git submodule add https://github.com/fmtlib/fmt.git vendor/fmt" in commands
    assert not [c for c in commands if c.startswith(("git init", "uv run pre-commit"))]


# --- edit_config ------------------------------------------------------------


def test_edit_config_changes_the_loaded_configuration(tmp_path):
    project = forge.init(tmp_path, CPP, "demo")
    forge.edit_config(project, {"cpp_std": "17"})
    assert project.configuration["cpp_std"] == "17"
    assert 'cpp_std = "17"' in project.configuration_file.read_text(encoding="utf-8")
