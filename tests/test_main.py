"""Tests for the Update tab of the text interface in atheneum_forge.main.

Each test drives the application headless with Textual's test driver, presses an Update tab button, and checks
the project directory and the status line. run_commands is faked so no test invokes git.
"""

import asyncio
from pathlib import Path

import pytest
from textual.widgets import Input, Static, TabbedContent

from atheneum_forge import forge
from atheneum_forge.engine import steps
from atheneum_forge.main import ForgeUI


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
