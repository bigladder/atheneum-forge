"""CLI tests for atheneum_forge.main_cli.

These lock in the exit codes for each failure path of the `init` and `generate` commands: every ForgeError from
the service, and a failed step after generation, exits with code 1. `--no-generate` returns before any step runs,
and the tests that generate fake run_commands, so these tests do not invoke git.
"""

from subprocess import CalledProcessError

import pytest
from typer.testing import CliRunner, Result

from atheneum_forge import forge
from atheneum_forge.engine import steps
from atheneum_forge.engine.errors import ProjectNotFoundError
from atheneum_forge.main_cli import app
from atheneum_forge.project_factory import Project

runner = CliRunner()


def _init_args(tmp_path, *extra):
    return ["init", str(tmp_path), "demo", "--type", "cpp", *extra]


def _exited_cleanly_with_1(result: Result) -> bool:
    return result.exit_code == 1 and isinstance(result.exception, SystemExit)


# --- init: layer not specified or unknown -----------------------------------


def test_init_without_type_exits_1(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path), "demo"])
    assert _exited_cleanly_with_1(result)


def test_init_with_unknown_type_exits_1(tmp_path):
    result = runner.invoke(app, ["init", str(tmp_path), "demo", "--type", "cobol"])
    assert _exited_cleanly_with_1(result)
    assert not (tmp_path / "forge.toml").exists()


# --- init: configuration ----------------------------------------------------


def test_init_creates_config_and_succeeds(tmp_path):
    result = runner.invoke(app, _init_args(tmp_path, "--no-generate"))
    assert result.exit_code == 0
    assert (tmp_path / "forge.toml").exists()


def test_init_existing_config_without_force_exits_1(tmp_path):
    assert runner.invoke(app, _init_args(tmp_path, "--no-generate")).exit_code == 0
    result = runner.invoke(app, _init_args(tmp_path, "--no-generate"))
    assert _exited_cleanly_with_1(result)


def test_init_existing_config_with_force_succeeds(tmp_path):
    assert runner.invoke(app, _init_args(tmp_path, "--no-generate")).exit_code == 0
    result = runner.invoke(app, _init_args(tmp_path, "--no-generate", "--force"))
    assert result.exit_code == 0


def test_init_creation_error_exits_1(tmp_path, monkeypatch):
    def explode(*args, **kwargs):
        raise ProjectNotFoundError("missing project")

    monkeypatch.setattr(Project, "create", explode)
    result = runner.invoke(app, _init_args(tmp_path, "--no-generate"))
    assert _exited_cleanly_with_1(result)


# --- init and generate: generation ------------------------------------------


def test_init_generation_error_exits_1(tmp_path, monkeypatch):
    def explode(*args, **kwargs):
        raise ProjectNotFoundError("project directory does not exist")

    monkeypatch.setattr(forge, "generate", explode)
    result = runner.invoke(app, _init_args(tmp_path))
    assert _exited_cleanly_with_1(result)


def test_step_failure_reports_files_and_exits_1(tmp_path, monkeypatch):
    def explode(commands):
        raise CalledProcessError(1, "git init")

    monkeypatch.setattr(steps, "run_commands", explode)
    result = runner.invoke(app, _init_args(tmp_path))
    assert _exited_cleanly_with_1(result)
    assert (tmp_path / "CMakeLists.txt").exists()


def test_generate_without_project_exits_1(tmp_path):
    result = runner.invoke(app, ["generate", str(tmp_path)])
    assert _exited_cleanly_with_1(result)


def test_generate_dry_run_writes_nothing(tmp_path):
    assert runner.invoke(app, _init_args(tmp_path, "--no-generate")).exit_code == 0
    result = runner.invoke(app, ["generate", str(tmp_path), "--dry-run"])
    assert result.exit_code == 0
    assert not (tmp_path / "CMakeLists.txt").exists()


# --- update -----------------------------------------------------------------


def test_update_without_project_exits_1(tmp_path):
    result = runner.invoke(app, ["update", str(tmp_path)])
    assert _exited_cleanly_with_1(result)


def test_update_runs_only_every_run_steps(tmp_path, monkeypatch):
    assert runner.invoke(app, _init_args(tmp_path, "--no-generate")).exit_code == 0
    commands: list[str] = []
    monkeypatch.setattr(steps, "run_commands", lambda batch: commands.extend(c for b in batch for c in b["cmds"]))

    result = runner.invoke(app, ["update", str(tmp_path)])

    assert result.exit_code == 0
    assert (tmp_path / "CMakeLists.txt").exists()
    assert "git submodule add https://github.com/fmtlib/fmt.git vendor/fmt" in commands
    assert not [c for c in commands if c.startswith("git init")]


# --- config set -------------------------------------------------------------


def test_config_set_writes_parameters(tmp_path):
    assert runner.invoke(app, _init_args(tmp_path, "--no-generate")).exit_code == 0
    result = runner.invoke(app, ["config", "set", str(tmp_path), "cpp_std=17", "use_app=true"])
    assert result.exit_code == 0
    text = (tmp_path / "forge.toml").read_text(encoding="utf-8")
    assert 'cpp_std = "17"' in text
    assert "use_app = true" in text


@pytest.mark.parametrize("assignment", ["cpp_std", "=17", "not_a_parameter=1", "use_app=maybe"])
def test_config_set_rejects_bad_assignment_and_keeps_file(tmp_path, assignment):
    assert runner.invoke(app, _init_args(tmp_path, "--no-generate")).exit_code == 0
    text = (tmp_path / "forge.toml").read_text(encoding="utf-8")
    result = runner.invoke(app, ["config", "set", str(tmp_path), assignment])
    assert _exited_cleanly_with_1(result)
    assert (tmp_path / "forge.toml").read_text(encoding="utf-8") == text
