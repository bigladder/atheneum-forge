"""Integration tests that generate whole projects and run forge again on them.

The snapshot tests record the generated tree of each layer as a hash per file, so that
refactors which should not change output can prove it. Set FORGE_UPDATE_SNAPSHOTS=1 to
rewrite the snapshot files after an intended change.

Tests marked xfail(strict=True) describe required behavior that forge does not have yet;
each one starts passing, and therefore failing the suite, when its fix lands, at which
point its marker is removed.
"""

import hashlib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from atheneum_forge.engine import registry
from atheneum_forge.engine.errors import ConfigurationInvalidError, UnknownLayerError
from atheneum_forge.engine.record import RecordedFile, content_hash, read_record
from atheneum_forge.engine.results import FileResult, FileStatus
from atheneum_forge.project_factory import Project

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = Path(__file__).resolve().parent / "snapshots"


def _generate_cpp(project_dir: Path) -> None:
    Project.create(project_dir, "cpp", "demo").generate()


def _generate_python(project_dir: Path) -> None:
    Project.create(project_dir, "python", "demo").generate()


def _generate_cpp_python(project_dir: Path) -> None:
    Project.create(project_dir, "cpp-python", "demo").generate()


def _rerun_cpp(project_dir: Path) -> list[FileResult]:
    return Project.open(project_dir).generate()


def _tree_fingerprint(project_dir: Path) -> dict[str, str]:
    """Map each generated path to a hash of its content, ignoring the year, line endings, and forge's own folder."""
    year = str(datetime.now().year)
    fingerprint = {}
    for path in sorted(project_dir.rglob("*")):
        relative = path.relative_to(project_dir).as_posix()
        if relative.split("/")[0] == ".forge":
            continue
        if path.is_dir():
            fingerprint[relative + "/"] = "directory"
        else:
            text = path.read_bytes().replace(b"\r\n", b"\n").replace(year.encode(), b"<YEAR>")
            fingerprint[relative] = hashlib.sha256(text).hexdigest()
    return fingerprint


def _changed_entries(results: list[FileResult]) -> list[FileResult]:
    return [r for r in results if r.changed]


# --- snapshots of initial generation -----------------------------------------


@pytest.mark.parametrize(
    "layer, generate", [("cpp", _generate_cpp), ("python", _generate_python), ("cpp-python", _generate_cpp_python)]
)
def test_generated_tree_matches_snapshot(tmp_path, layer, generate):
    project_dir = tmp_path / "demo"
    generate(project_dir)
    actual = _tree_fingerprint(project_dir)
    snapshot_file = SNAPSHOT_DIR / f"{layer}.json"

    if os.environ.get("FORGE_UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT_DIR.mkdir(exist_ok=True)
        snapshot_file.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    expected = json.loads(snapshot_file.read_text(encoding="utf-8"))
    changed = sorted(p for p in expected.keys() | actual.keys() if expected.get(p) != actual.get(p))
    assert not changed, f"Generated {layer} tree differs from snapshot at: {changed}"


# --- running forge again on an existing project ------------------------------


def test_update_lists_source_added_after_generation(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    (project_dir / "src" / "widget.cpp").write_text("int widget;\n", encoding="utf-8")

    _rerun_cpp(project_dir)

    assert "widget.cpp" in (project_dir / "src" / "CMakeLists.txt").read_text(encoding="utf-8")


def test_update_of_file_without_listed_suffix_merges(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    clang_tidy = project_dir / ".clang-tidy"
    clang_tidy.write_text(clang_tidy.read_text(encoding="utf-8") + "# local addition\n", encoding="utf-8")

    _rerun_cpp(project_dir)

    assert "# local addition" in clang_tidy.read_text(encoding="utf-8")


def test_rerun_leaves_skipped_file_untouched(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    config_file = project_dir / "forge.toml"
    config_file.write_text('skip = [".clang-tidy"]\n' + config_file.read_text(encoding="utf-8"), encoding="utf-8")
    clang_tidy = project_dir / ".clang-tidy"
    clang_tidy.write_text("Checks: '-*'\n", encoding="utf-8")

    results = _rerun_cpp(project_dir)

    assert clang_tidy.read_text(encoding="utf-8") == "Checks: '-*'\n"
    assert [r.status for r in results if r.path.name == ".clang-tidy"] == [FileStatus.SKIPPED_BY_CONFIG]


def test_file_with_condition_follows_its_setting(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    assert not (project_dir / "app" / "CMakeLists.txt").exists()
    config_file = project_dir / "forge.toml"
    config_file.write_text(
        config_file.read_text(encoding="utf-8").replace("# use_app = false", "use_app = true"), encoding="utf-8"
    )

    _rerun_cpp(project_dir)

    assert (project_dir / "app" / "CMakeLists.txt").exists()


def test_rerun_replaces_edited_managed_file_and_keeps_backup(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    dockerfile = project_dir / "Dockerfile.format"
    generated = dockerfile.read_text(encoding="utf-8")
    dockerfile.write_text(generated + "# local edit\n", encoding="utf-8")

    results = _rerun_cpp(project_dir)

    assert dockerfile.read_text(encoding="utf-8") == generated
    backup = project_dir / ".forge" / "backup" / "Dockerfile.format"
    assert backup.read_text(encoding="utf-8") == generated + "# local edit\n"
    assert [r for r in results if r.status is FileStatus.REPLACE]


def test_rerun_with_unchanged_config_changes_nothing(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    before = _tree_fingerprint(project_dir)

    results = _rerun_cpp(project_dir)

    assert _changed_entries(results) == []
    assert _tree_fingerprint(project_dir) == before


def test_rerun_after_config_edit_replaces_setting(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    config_file = project_dir / "forge.toml"
    config_file.write_text(
        config_file.read_text(encoding="utf-8").replace('cpp_std = "20"', 'cpp_std = "17"'), encoding="utf-8"
    )

    _rerun_cpp(project_dir)

    main_cmake = (project_dir / "CMakeLists.txt").read_text(encoding="utf-8")
    assert re.findall(r"set\(CMAKE_CXX_STANDARD \d+\)", main_cmake) == ["set(CMAKE_CXX_STANDARD 17)"]


# --- the record of the last run ------------------------------------------------


def _edit_and_rerun(project_dir: Path, edits: dict[str, str]) -> tuple[dict, dict[str, FileResult]]:
    """Set parameters, run forge again, and return the changed settings and the result for each relative path."""
    project = Project.open(project_dir)
    project.edit_config(edits)
    changed = project.changed_settings()
    results = {r.path.relative_to(project.target_dir).as_posix(): r for r in project.generate()}
    return changed, results


def test_generation_writes_record(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)

    recorded = read_record(project_dir.resolve())

    assert recorded is not None
    assert recorded.layers == ["cpp"]
    assert recorded.settings["project_name"] == "demo"
    assert "files_src" not in recorded.settings  # private parameters are not settings
    cmake = (project_dir / "CMakeLists.txt").read_text(encoding="utf-8")
    assert recorded.files["CMakeLists.txt"] == RecordedFile(content_hash(cmake), content_hash(cmake))


def test_dry_run_writes_no_record(tmp_path):
    project_dir = tmp_path / "demo"
    Project.create(project_dir, "cpp", "demo").generate(dry_run=True)
    assert not (project_dir / ".forge").exists()


def test_rerun_reports_changed_settings(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)

    changed, _ = _edit_and_rerun(project_dir, {"cpp_std": "17", "project_short_description": "Widgets"})

    assert changed == {"cpp_std": ("20", "17"), "project_short_description": ("", "Widgets")}
    assert Project.open(project_dir).changed_settings() == {}


def test_rerun_updates_unedited_managed_file_without_backup(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)

    _, results = _edit_and_rerun(project_dir, {"clang_format_version": "18"})

    assert results["Dockerfile.format"].status is FileStatus.UPDATE
    assert "18" in (project_dir / "Dockerfile.format").read_text(encoding="utf-8")
    assert not (project_dir / ".forge" / "backup").exists()


def test_rerun_reports_edited_managed_file(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    dockerfile = project_dir / "Dockerfile.format"
    dockerfile.write_text(dockerfile.read_text(encoding="utf-8") + "# local edit\n", encoding="utf-8")

    results = {r.path.name: r for r in _rerun_cpp(project_dir)}

    assert results["Dockerfile.format"].status is FileStatus.REPLACE
    assert results["Dockerfile.format"].detail.startswith("edited since the last run; previous content is in")


def test_rerun_reports_file_no_longer_generated_and_keeps_it(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    _edit_and_rerun(project_dir, {"use_app": "true"})

    _, results = _edit_and_rerun(project_dir, {"use_app": "false"})

    assert results["app/CMakeLists.txt"].status is FileStatus.NOT_GENERATED
    assert (project_dir / "app" / "CMakeLists.txt").exists()
    _, results = _edit_and_rerun(project_dir, {})
    assert results["app/CMakeLists.txt"].status is FileStatus.NOT_GENERATED  # reported until it is deleted


def test_rerun_reports_outdated_onetime_file_and_leaves_it(tmp_path):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    _edit_and_rerun(project_dir, {"use_taskfile": "true"})
    taskfile = (project_dir / "Taskfile.yml").read_text(encoding="utf-8")

    _, results = _edit_and_rerun(project_dir, {"clang_format_version": "18"})

    assert results["Taskfile.yml"].status is FileStatus.OUTDATED_ONETIME
    assert (project_dir / "Taskfile.yml").read_text(encoding="utf-8") == taskfile
    assert results["LICENSE.txt"].status is FileStatus.SKIPPED_ONETIME


@pytest.mark.parametrize(
    "old, new, message",
    [
        ('project_name = "demo"', 'project_name = "renamed"', "cannot rename"),
        ('project_type = "cpp"', 'project_type = "python"', "cannot change the type"),
    ],
)
def test_rerun_refuses_changed_identity(tmp_path, old, new, message):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    config_file = project_dir / "forge.toml"
    config_file.write_text(config_file.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    before = _tree_fingerprint(project_dir)

    with pytest.raises(ConfigurationInvalidError, match=message):
        Project.open(project_dir).generate(dry_run=True)
    with pytest.raises(ConfigurationInvalidError, match=message):
        Project.open(project_dir).generate()
    assert _tree_fingerprint(project_dir) == before

    (project_dir / ".forge" / "record.toml").unlink()
    Project.open(project_dir).generate()


# --- mix-in layers --------------------------------------------------------------


@pytest.fixture
def docs_mix_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Add a mix-in layer named docs, which generates docs/index.md, to the layers the registry searches."""
    layer_dir = tmp_path / "layers" / "docs"
    layer_dir.mkdir(parents=True)
    (layer_dir / "manifest.toml").write_text(
        'manifest_version = 1\nmix_in = true\nfiles = [{from="index.md.j2", to="docs"}]\n', encoding="utf-8"
    )
    (layer_dir / "index.md.j2").write_text("# {{ project_name }}\n", encoding="utf-8")
    monkeypatch.setattr(registry, "SEARCH_PATHS", (tmp_path / "layers", registry.LAYERS_DIR))


def _replace_in_config(project_dir: Path, old: str, new: str) -> None:
    config_file = project_dir / "forge.toml"
    config_file.write_text(config_file.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def test_mix_in_can_be_added_and_removed(tmp_path, docs_mix_in):
    project_dir = tmp_path / "demo"
    _generate_cpp(project_dir)
    _replace_in_config(project_dir, 'project_type = "cpp"', 'layers = ["cpp", "docs"]')

    project = Project.open(project_dir)
    changed = project.changed_settings()
    results = {r.path.relative_to(project.target_dir).as_posix(): r for r in project.generate()}

    assert changed["layers"] == (None, ["cpp", "docs"])
    assert results["docs/index.md"].status is FileStatus.RENDER
    assert (project_dir / "docs" / "index.md").read_text(encoding="utf-8") == "# demo\n"
    _replace_in_config(project_dir, 'layers = ["cpp", "docs"]', 'layers = ["cpp"]')
    results = {r.path.name: r for r in _rerun_cpp(project_dir)}
    assert results["index.md"].status is FileStatus.NOT_GENERATED


@pytest.mark.parametrize(
    "layers, error, message",
    [
        ('layers = ["cpp"]\nproject_type = "cpp"\n', ConfigurationInvalidError, "sets both"),
        ("layers = []\n", ConfigurationInvalidError, "list its layers"),
        ('layers = ["docs"]\n', UnknownLayerError, "'docs'"),
        ('project_type = "base"\n', UnknownLayerError, "'base'"),
        ('layers = ["cpp", "python"]\n', ConfigurationInvalidError, "'python' is a project type, not a mix-in"),
    ],
)
def test_layers_name_one_project_type_followed_by_mix_ins(tmp_path, docs_mix_in, layers, error, message):
    (tmp_path / "forge.toml").write_text('project_name = "demo"\n' + layers, encoding="utf-8")
    with pytest.raises(error, match=message):
        Project.open(tmp_path)


# --- updating the atheneum-forge repository itself ---------------------------


def _copy_repository_files(destination: Path) -> list[Path]:
    """Copy the repository files that the Python layer generates, merges into, or reads, and return them."""
    names = ["forge.toml", "pyproject.toml", "README.md", "LICENSE.txt", ".gitignore", ".pre-commit-config.yaml"]
    copied = [name for name in names + [".python-version"] if (REPO_ROOT / name).exists()]
    copied += [p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / ".github" / "workflows").glob("*.yaml")]
    for name in copied:
        (destination / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / name, destination / name)
    (destination / "atheneum_forge").mkdir()
    return [Path(name) for name in copied]


def test_self_update_leaves_repository_files_unchanged(tmp_path):
    copied = _copy_repository_files(tmp_path)
    before = {name: (tmp_path / name).read_bytes() for name in copied}

    results = Project.open(tmp_path).generate()

    assert {name: (tmp_path / name).read_bytes() for name in copied} == before
    assert not [r for r in results if r.status in {FileStatus.UPDATE, FileStatus.REPLACE}]
    assert not (tmp_path / "test").exists()
