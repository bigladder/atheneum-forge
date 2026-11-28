"""Unit tests for atheneum_forge.project_factory internals.

These exercise methods that previously had no coverage: the git-detection
comparison, the config-editing routine, and the file-processing engine.
Instances are built with ``__new__`` to bypass the filesystem-heavy ``__init__``
and set only the attributes each method actually touches.
"""

import os
from subprocess import CalledProcessError

import pytest
from jinja2 import Environment, FileSystemLoader

from atheneum_forge.engine import steps
from atheneum_forge.engine.errors import ConfigurationInvalidError, ProjectNotFoundError, UnknownLayerError
from atheneum_forge.engine.files import ProjectFile
from atheneum_forge.engine.manifest import Manifest
from atheneum_forge.engine.plan import apply_plan
from atheneum_forge.engine.results import FileStatus
from atheneum_forge.project_factory import Project


def _bare_project(tmp_path, environment=None):
    """Build a Project without running __init__ (no template/config setup)."""
    project = Project.__new__(Project)
    project.target_dir = tmp_path
    project.environment = environment
    project.do_not_update = set()
    project.manifest = Manifest()
    project.configuration = {}
    return project


# ---------------------------------------------------------------------------
# steps.is_git_repo (high-priority gap #3)
#
# run_commands is faked so the comparison logic is tested deterministically
# across platforms; the previous code compared raw stdout (trailing newline,
# git's forward slashes) against os.getcwd() and so was effectively always False.
# ---------------------------------------------------------------------------


def test_is_git_repo_true_ignores_trailing_newline(tmp_path, monkeypatch):
    # git appends a newline; the function must still match the current directory.
    monkeypatch.setattr(steps, "run_commands", lambda commands: [os.getcwd() + "\n"])
    assert steps.is_git_repo(tmp_path) is True


def test_is_git_repo_false_when_toplevel_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(steps, "run_commands", lambda commands: [os.path.join(os.getcwd(), "nested") + "\n"])
    assert steps.is_git_repo(tmp_path) is False


def test_is_git_repo_false_on_called_process_error(tmp_path, monkeypatch):
    def explode(commands):
        raise CalledProcessError(128, "git rev-parse")

    monkeypatch.setattr(steps, "run_commands", explode)
    assert steps.is_git_repo(tmp_path) is False


def test_step_commands_follow_manifest_order_options_and_run_kind(tmp_path, monkeypatch):
    project = _bare_project(tmp_path)
    project.configuration = {"deps": [{"name": "fmt", "git_url": "u", "git_checkout": "main"}]}
    project.manifest = Manifest(steps=["git-init", "pre-commit-uv", "vendor-submodules"])
    monkeypatch.setattr(steps, "is_git_repo", lambda target_directory: False)

    def commands(options, initializing=True):
        return [cmd for c in project.step_commands(options, initializing) for cmd in c["cmds"]]

    assert commands({steps.GIT_INIT}) == [
        "git init --initial-branch=main",
        "git add .",
        'git commit -m "Initial commit"',
        "uv run pre-commit install",
    ]
    assert commands({steps.SUBMODULE_INIT})[0] == "git submodule add u vendor/fmt"
    assert commands({steps.GIT_INIT}, initializing=False) == []
    assert commands({steps.SUBMODULE_INIT}, initializing=False)[0] == "git submodule add u vendor/fmt"


# ---------------------------------------------------------------------------
# edit_config (high-priority gap #4)
# ---------------------------------------------------------------------------


def _config_project(tmp_path, text, parameters):
    (tmp_path / "forge.toml").write_text(text, encoding="utf-8")
    project = _bare_project(tmp_path)
    project.manifest = Manifest(parameters=parameters)
    return project, tmp_path / "forge.toml"


def test_edit_config_updates_and_uncomments(tmp_path):
    project, config_file = _config_project(
        tmp_path,
        'project_name = "Demo"\n# start_year = 2026\n',
        {"project_name": {"type": "str"}, "start_year": {"type": "int"}},
    )
    project.edit_config({"start_year": "2030"})
    contents = config_file.read_text(encoding="utf-8")
    assert "start_year = 2030" in contents  # integers are written unquoted
    assert "# start_year" not in contents  # the comment marker is removed
    assert 'project_name = "Demo"' in contents


def test_edit_config_matches_parameter_exactly(tmp_path):
    # "version" must not also clobber "version_major" via a substring match.
    project, config_file = _config_project(
        tmp_path,
        "version = 1\nversion_major = 0\n",
        {"version": {"type": "int"}, "version_major": {"type": "int"}},
    )
    project.edit_config({"version": "9"})
    contents = config_file.read_text(encoding="utf-8")
    assert "version = 9" in contents
    assert "version_major = 0" in contents


def test_edit_config_writes_typed_values_and_keeps_other_lines(tmp_path):
    project, config_file = _config_project(
        tmp_path,
        '# description = ""\n# use_app = false\nname = "fmt" # <- name of the dependency\n',
        {"description": {"type": "str"}, "use_app": {"type": "bool"}},
    )
    project.edit_config({"description": "Widget library", "use_app": "true"})
    contents = config_file.read_text(encoding="utf-8")
    assert 'description = "Widget library"' in contents
    assert "use_app = true" in contents
    assert 'name = "fmt" # <- name of the dependency' in contents


@pytest.mark.parametrize("name", ["not_a_real_parameter", "package_name"])
def test_edit_config_rejects_unsettable_parameter_and_keeps_file(tmp_path, name):
    text = 'project_name = "Demo"\nversion = 1\n'
    project, config_file = _config_project(
        tmp_path,
        text,
        {"project_name": {"type": "str"}, "version": {"type": "int"}, "package_name": {"type": "str", "private": True}},
    )
    with pytest.raises(ConfigurationInvalidError, match=r"\['project_name', 'version'\]"):
        project.edit_config({name: "x"})
    assert config_file.read_text(encoding="utf-8") == text


def test_edit_config_without_file_raises_project_not_found(tmp_path):
    project = _bare_project(tmp_path)
    project.manifest = Manifest(parameters={"start_year": {"type": "int"}})
    with pytest.raises(ProjectNotFoundError):
        project.edit_config({"start_year": "2030"})
    assert not (tmp_path / "forge.toml").exists()


@pytest.mark.parametrize("edit", [{"start_year": "soon"}, {"use_app": "maybe"}])
def test_edit_config_rejects_unconvertible_value_and_keeps_file(tmp_path, edit):
    text = "# start_year = 2026\n# use_app = false\n"
    project, config_file = _config_project(tmp_path, text, {"start_year": {"type": "int"}, "use_app": {"type": "bool"}})
    with pytest.raises(ConfigurationInvalidError, match=next(iter(edit))):
        project.edit_config(edit)
    assert config_file.read_text(encoding="utf-8") == text


def test_edit_config_adds_missing_parameter_before_first_table(tmp_path):
    project, config_file = _config_project(
        tmp_path,
        'project_name = "Demo"\n[[deps]]\nname = "fmt"\n',
        {"project_name": {"type": "str"}, "name": {"type": "str"}, "start_year": {"type": "int"}},
    )
    project.edit_config({"start_year": "2030", "name": "widget"})
    assert config_file.read_text(encoding="utf-8") == (
        'project_name = "Demo"\nstart_year = 2030\nname = "widget"\n[[deps]]\nname = "fmt"\n'
    )


def test_edit_config_restores_file_when_configuration_does_not_load(tmp_path):
    project = Project.create(tmp_path, "cpp", "demo")
    text = project.configuration_file.read_text(encoding="utf-8")
    with pytest.raises(ConfigurationInvalidError, match="cpp_std"):
        project.edit_config({"cpp_std": "11"})
    assert project.configuration_file.read_text(encoding="utf-8") == text
    assert project.configuration["cpp_std"] == "20"


# ---------------------------------------------------------------------------
# _plan_single_file and apply_plan (high-priority gap #5)
# ---------------------------------------------------------------------------


def _apply_single_file(project, source, dest, mode="merge", copyright_text="", template_name=""):  # noqa: PLR0913, PLR0917
    """Plan one file and apply the plan, returning the result; a template_name marks the source as a template."""
    planned = project._plan_single_file(
        ProjectFile(source, dest, mode, bool(copyright_text), bool(template_name), template_name), copyright_text
    )
    return apply_plan([planned])[0]


def test_single_file_copy(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("hello", encoding="utf-8")
    dest = tmp_path / "out" / "dest.txt"  # parent does not exist yet
    status = _apply_single_file(project, source, dest)
    assert status.status is FileStatus.COPY
    assert dest.read_text(encoding="utf-8") == "hello"


def test_single_file_skips_onetime_existing(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("new", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    dest.write_text("original", encoding="utf-8")
    status = _apply_single_file(project, source, dest, mode="onetime")
    assert status.status is FileStatus.SKIPPED_ONETIME
    assert dest.read_text(encoding="utf-8") == "original"  # left untouched


def test_single_file_missing_source(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "does_not_exist.txt"
    dest = tmp_path / "dest.txt"
    status = _apply_single_file(project, source, dest)
    assert status.status is FileStatus.SKIPPED_NO_SOURCE
    assert not dest.exists()


def test_single_file_make_dir(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "a_source_dir"
    source.mkdir()
    dest = tmp_path / "made_dir"
    status = _apply_single_file(project, source, dest)
    assert status.status is FileStatus.MAKE_DIR
    assert dest.is_dir()


def test_single_file_up_to_date(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("same", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    dest.write_text("same", encoding="utf-8")
    status = _apply_single_file(project, source, dest)
    assert status.status is FileStatus.UP_TO_DATE


def test_single_file_update_merges_and_backs_up(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("line-a\nline-b\nline-c\n", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    dest.write_text("line-a\nline-c\n", encoding="utf-8")
    status = _apply_single_file(project, source, dest)
    assert status.status is FileStatus.UPDATE
    assert "line-b" in dest.read_text(encoding="utf-8")  # source-only line merged in
    backup = tmp_path / ".forge" / "backup" / "dest.txt"
    assert backup.read_text(encoding="utf-8") == "line-a\nline-c\n"
    assert str(status) == f"{'UPDATE':<20}: {dest} (previous content is in {backup})"
    assert sorted(p.name for p in tmp_path.iterdir()) == [".forge", "dest.txt", "src.txt"]


def test_single_file_merge_that_adds_nothing_is_up_to_date(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("line-a\n", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    dest.write_text("line-a\nlocal line\n", encoding="utf-8")
    status = _apply_single_file(project, source, dest)
    assert status.status is FileStatus.UP_TO_DATE
    assert dest.read_text(encoding="utf-8") == "line-a\nlocal line\n"
    assert not (tmp_path / ".forge").exists()


def test_single_file_render_template(tmp_path):
    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    (template_dir / "greeting.txt").write_text("Hello {{ name }}!", encoding="utf-8")
    environment = Environment(loader=FileSystemLoader(template_dir, encoding="utf-8"), keep_trailing_newline=True)
    project = _bare_project(tmp_path, environment=environment)
    project.configuration = {"name": "World"}
    source = template_dir / "greeting.txt"
    dest = tmp_path / "greeting.txt"
    status = _apply_single_file(project, source, dest, copyright_text="// (C)\n", template_name="greeting.txt")
    assert status.status is FileStatus.RENDER
    assert dest.read_text(encoding="utf-8") == "// (C)\nHello World!"


def test_plan_writes_nothing(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("line-a\nline-b\n", encoding="utf-8")
    new = tmp_path / "new.txt"
    existing = tmp_path / "existing.txt"
    existing.write_text("line-a\n", encoding="utf-8")
    planned = [project._plan_single_file(ProjectFile(source, dest, "merge", False)) for dest in (new, existing)]
    assert [p.status for p in planned] == [FileStatus.COPY, FileStatus.UPDATE]
    assert planned[1].contents == "line-a\nline-b\n"
    assert not new.exists()
    assert existing.read_text(encoding="utf-8") == "line-a\n"


def test_single_file_managed_copy_replaces_and_backs_up(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("forge\n", encoding="utf-8")
    dest = tmp_path / "out" / "dest.txt"
    dest.parent.mkdir()
    dest.write_text("user\n", encoding="utf-8")
    status = _apply_single_file(project, source, dest, mode="managed")
    assert status.status is FileStatus.REPLACE
    assert dest.read_text(encoding="utf-8") == "forge\n"
    backup = tmp_path / ".forge" / "backup" / "out" / "dest.txt"
    assert backup.read_text(encoding="utf-8") == "user\n"
    assert str(status) == f"{'REPLACE':<20}: {dest} (previous content is in {backup})"


def test_single_file_managed_copy_up_to_date_writes_no_backup(tmp_path):
    project = _bare_project(tmp_path)
    source = tmp_path / "src.txt"
    source.write_text("forge\n", encoding="utf-8")
    dest = tmp_path / "dest.txt"
    dest.write_text("// (C)\nforge\n", encoding="utf-8")
    status = _apply_single_file(project, source, dest, mode="managed", copyright_text="// (C)\n")
    assert status.status is FileStatus.UP_TO_DATE
    assert not (tmp_path / ".forge").exists()


# ---------------------------------------------------------------------------
# Project.open: errors for projects that cannot be opened
# ---------------------------------------------------------------------------


def test_open_without_configuration_raises_project_not_found(tmp_path):
    with pytest.raises(ProjectNotFoundError):
        Project.open(tmp_path)


@pytest.mark.parametrize(
    "text, error",
    [
        ("project_type = [", ConfigurationInvalidError),
        ('project_name = "demo"\n', ConfigurationInvalidError),
        ('project_type = "cobol"\n', UnknownLayerError),
    ],
)
def test_open_with_unusable_configuration_raises(tmp_path, text, error):
    (tmp_path / "forge.toml").write_text(text, encoding="utf-8")
    with pytest.raises(error):
        Project.open(tmp_path)
