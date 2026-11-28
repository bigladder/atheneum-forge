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

from atheneum_forge import project_factory
from atheneum_forge.engine import config
from atheneum_forge.engine.results import FileResult, FileStatus

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = Path(__file__).resolve().parent / "snapshots"


def _generate_cpp(project_dir: Path) -> None:
    project_factory.GeneratedProject(project_dir, "cpp", "demo").generate(project_dir)


def _generate_python(project_dir: Path) -> None:
    project_factory.GeneratedProject(project_dir, "python", "demo").generate(project_dir)


def _rerun_cpp(project_dir: Path) -> list[FileResult]:
    return project_factory.GeneratedProject.open(project_dir).generate(project_dir)


def _tree_fingerprint(project_dir: Path) -> dict[str, str]:
    """Map each generated path to a hash of its content, ignoring the year and line endings."""
    year = str(datetime.now().year)
    fingerprint = {}
    for path in sorted(project_dir.rglob("*")):
        relative = path.relative_to(project_dir).as_posix()
        if path.is_dir():
            fingerprint[relative + "/"] = "directory"
        else:
            text = path.read_bytes().replace(b"\r\n", b"\n").replace(year.encode(), b"<YEAR>")
            fingerprint[relative] = hashlib.sha256(text).hexdigest()
    return fingerprint


def _changed_entries(results: list[FileResult]) -> list[FileResult]:
    return [r for r in results if r.changed]


# --- snapshots of initial generation -----------------------------------------


@pytest.mark.parametrize("layer, generate", [("cpp", _generate_cpp), ("python", _generate_python)])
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


# --- updating the atheneum-forge repository itself ---------------------------


def _copy_repository_files(destination: Path) -> None:
    """Copy the repository files that the Python layer generates or merges into."""
    for name in ["pyproject.toml", "README.md", "LICENSE.txt", ".gitignore", ".pre-commit-config.yaml"]:
        if (REPO_ROOT / name).exists():
            shutil.copy2(REPO_ROOT / name, destination / name)
    workflows = destination / ".github" / "workflows"
    workflows.mkdir(parents=True)
    for workflow in (REPO_ROOT / ".github" / "workflows").glob("*.yaml"):
        shutil.copy2(workflow, workflows / workflow.name)
    (destination / "atheneum_forge").mkdir()


@pytest.mark.xfail(strict=True, reason="pyproject.toml merge adds a static version and replaces the description")
def test_self_update_preserves_repository_pyproject(tmp_path):
    original = config.read_toml(REPO_ROOT / "pyproject.toml")["project"]
    _copy_repository_files(tmp_path)

    project_factory.GeneratedProject(tmp_path, "python", "atheneum-forge").generate(tmp_path)

    updated_text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    updated = config.read_toml(tmp_path / "pyproject.toml")["project"]
    assert not ("version" in updated and "version" in updated.get("dynamic", []))
    assert updated["description"] == original["description"]
    assert "# enable RUF027 and others" in updated_text
