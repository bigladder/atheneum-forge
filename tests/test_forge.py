"""Tests for atheneum_forge.forge.AtheneumForge.initialize_configuration.

These lock in the error behavior of the orchestration layer: construction and
generation failures propagate (the library re-raises so the caller can surface
them), while a git/submodule failure is logged but does not abort once the
project files already exist. Constructing a generator only creates/validates the
config file (no subprocess), so most tests are hermetic; the git-failure test
stubs generation and fakes run_commands to avoid touching git.
"""

from subprocess import CalledProcessError

import pytest

from atheneum_forge import project_factory
from atheneum_forge.engine import steps
from atheneum_forge.engine.errors import ConfigurationExistsError, ForgeError, ProjectNotFoundError, UnknownLayerError
from atheneum_forge.forge import AtheneumForge

CPP = "cpp"


# --- deliberate control flow ------------------------------------------------


def test_missing_type_raises_forge_error(tmp_path):
    forge = AtheneumForge()
    with pytest.raises(ForgeError):
        forge.initialize_configuration(tmp_path, "demo")  # type defaults to none


def test_unknown_type_raises_unknown_layer_error(tmp_path):
    with pytest.raises(UnknownLayerError, match="cobol"):
        AtheneumForge().initialize_configuration(tmp_path, "demo", type="cobol", generate=False)


# --- step 1: generator construction -----------------------------------------


def test_config_only_init_creates_config(tmp_path):
    forge = AtheneumForge()
    forge.initialize_configuration(tmp_path, "demo", type=CPP, generate=False)
    assert (tmp_path / "forge.toml").exists()
    assert forge.generator is not None


def test_existing_config_without_force_raises(tmp_path):
    AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP, generate=False)
    with pytest.raises(ConfigurationExistsError):
        AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP, generate=False)


def test_existing_config_with_force_succeeds(tmp_path):
    AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP, generate=False)
    AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP, generate=False, force=True)
    assert (tmp_path / "forge.toml").exists()


def test_construction_error_propagates(tmp_path, monkeypatch):
    def explode(*args, **kwargs):
        raise ProjectNotFoundError("missing project")

    monkeypatch.setattr(project_factory, "GeneratedProject", explode)
    with pytest.raises(ProjectNotFoundError):
        AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP, generate=False)


# --- step 2: generation -----------------------------------------------------


def test_generation_error_propagates(tmp_path, monkeypatch):
    def explode(*args, **kwargs):
        raise ProjectNotFoundError("project directory does not exist")

    monkeypatch.setattr(AtheneumForge, "generate_project_files", explode)
    with pytest.raises(ProjectNotFoundError):
        AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP)  # generate is on by default


def test_git_failure_does_not_abort(tmp_path, monkeypatch):
    # Stub generation so the test focuses purely on the git-init step.
    monkeypatch.setattr(project_factory.GeneratedProject, "generate", lambda self, project_path, dry_run=False: [])

    def explode(commands):
        raise CalledProcessError(1, "git")

    monkeypatch.setattr(steps, "run_commands", explode)
    forge = AtheneumForge()
    # Should return normally despite the git failure; the config file is still produced.
    forge.initialize_configuration(tmp_path, "demo", type=CPP)
    assert (tmp_path / "forge.toml").exists()


# --- update -----------------------------------------------------------------


def test_update_adds_dependencies_without_initialization_steps(tmp_path, monkeypatch):
    AtheneumForge().initialize_configuration(tmp_path, "demo", type=CPP, generate=False)
    commands: list[str] = []
    monkeypatch.setattr(steps, "run_commands", lambda batch: commands.extend(c for b in batch for c in b["cmds"]))

    AtheneumForge().update_project_files(tmp_path)

    assert (tmp_path / "CMakeLists.txt").exists()
    assert "git submodule add https://github.com/fmtlib/fmt.git vendor/fmt" in commands
    assert not [c for c in commands if c.startswith(("git init", "uv run pre-commit"))]
