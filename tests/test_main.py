"""Tests for the Initial and Update tabs of the text interface in atheneum_forge.main.

Each test drives the application headless with Textual's test driver, presses buttons, and checks the project
directory and the status line. run_commands is faked so no test invokes git.
"""

import asyncio
from pathlib import Path

import pytest
from textual.widgets import Input, Select, Static, TabbedContent

from atheneum_forge import forge
from atheneum_forge.engine import steps
from atheneum_forge.main import ConfirmOverwrite, ForgeUI


def _press_update_button(project_path: Path | None, button: str) -> str:
    """Enter the project path in the Update tab, press the button, and return the status text."""

    async def drive() -> str:
        app = ForgeUI()
        async with app.run_test(size=(160, 50)) as pilot:
            app.query_one(TabbedContent).active = "update_pane"
            await pilot.pause()
            app.query_one("#update_path", Input).value = str(project_path) if project_path else ""
            await pilot.click(f"#{button}")
            await pilot.pause()
            return str(app.query_one("#status_text", Static).content)

    return asyncio.run(drive())


@pytest.fixture
def no_commands(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    commands: list[str] = []
    monkeypatch.setattr(steps, "run_commands", lambda batch: commands.extend(c for b in batch for c in b["cmds"]))
    return commands


def test_preview_update_writes_nothing(tmp_path, no_commands):
    forge.init(tmp_path, "cpp", "demo")
    status = _press_update_button(tmp_path, "preview_update")
    assert "Preview" in status
    assert not (tmp_path / "CMakeLists.txt").exists()
    assert no_commands == []


def test_update_generates_files(tmp_path, no_commands):
    forge.init(tmp_path, "cpp", "demo")
    status = _press_update_button(tmp_path, "update_project")
    assert "updated" in status
    assert (tmp_path / "CMakeLists.txt").exists()
    assert "git submodule add https://github.com/fmtlib/fmt.git vendor/fmt" in no_commands


def test_update_without_project_shows_error(tmp_path, no_commands):
    status = _press_update_button(tmp_path, "update_project")
    assert "No forge configuration" in status


def test_update_without_path_asks_for_one(no_commands):
    assert _press_update_button(None, "update_project") == "Enter the project directory to update."


# --- Initial tab: confirmation before overwriting forge.toml --------------------

EXISTING_CONFIGURATION = 'project_name = "old"\nproject_type = "cpp"\n'


def _configure(project_path: Path, answer: str | None) -> tuple[str, bool]:
    """Configure a cpp project at project_path with the Configure only button, press the answer button if the
    confirmation dialog appears, and return the status text and whether the dialog appeared."""

    async def drive() -> tuple[str, bool]:
        app = ForgeUI()
        async with app.run_test(size=(160, 50)) as pilot:
            app.query_one("#project_parent", Input).value = str(project_path.parent)
            app.query_one("#project_subdirectory", Input).value = project_path.name
            app.query_one("#project_type", Select).value = "cpp"
            await pilot.pause()
            await pilot.click("#configure_only")
            await pilot.pause()
            asked = isinstance(app.screen, ConfirmOverwrite)
            if asked and answer == "escape":
                await pilot.press("escape")
            elif asked and answer:
                await pilot.click(f"#{answer}")
            await pilot.pause()
            return str(app.query_one("#status_text", Static).content), asked

    return asyncio.run(drive())


def test_configure_without_configuration_does_not_ask(tmp_path, no_commands):
    status, asked = _configure(tmp_path / "demo", None)
    assert not asked
    assert "configured" in status
    assert 'project_type = "cpp"' in (tmp_path / "demo" / "forge.toml").read_text(encoding="utf-8")


@pytest.mark.parametrize("answer", ["keep_configuration", "escape"])
def test_configure_keeps_existing_configuration_unless_confirmed(tmp_path, no_commands, answer):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "forge.toml").write_text(EXISTING_CONFIGURATION, encoding="utf-8")

    status, asked = _configure(tmp_path / "demo", answer)

    assert asked
    assert status.startswith("Kept")
    assert (tmp_path / "demo" / "forge.toml").read_text(encoding="utf-8") == EXISTING_CONFIGURATION


def test_configure_overwrites_existing_configuration_when_confirmed(tmp_path, no_commands):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "forge.toml").write_text(EXISTING_CONFIGURATION, encoding="utf-8")

    status, asked = _configure(tmp_path / "demo", "confirm_overwrite")

    assert asked
    assert "configured" in status
    assert 'project_name = "demo"' in (tmp_path / "demo" / "forge.toml").read_text(encoding="utf-8")
