# SPDX-FileCopyrightText: © 2025 Big Ladder Software <info@bigladdersoftware.com>
# SPDX-License-Identifier: BSD-3-Clause

import sys

if sys.version_info >= (3, 12):
    from typing import override
else:
    from typing_extensions import override

import logging
from pathlib import Path
from typing import Iterable

from textual import on
from textual.app import App, ComposeResult
from textual.containers import Grid, Horizontal, HorizontalGroup, VerticalGroup
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    DirectoryTree,
    Footer,
    Header,
    Input,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from . import forge
from .engine import registry
from .engine.errors import ForgeError
from .project_factory import FORGE_CONFIG, Project

logger = logging.getLogger("forge")


class FolderTree(DirectoryTree):
    """Tree that shows only the entries that are folders."""

    def __init__(
        self,
        path: str | Path,
        title: str,
        *,
        name: str | None = None,
        id: str | None = None,
        classes: str | None = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(path, name=name, id=id, classes=classes, disabled=disabled)
        self.border_title = title

    @override
    def filter_paths(self, paths: Iterable[Path]) -> Iterable[Path]:
        return [path for path in paths if path.is_dir()]


class ConfirmOverwrite(ModalScreen[bool]):
    """A dialog that asks whether to overwrite an existing forge.toml; it returns True to overwrite."""

    BINDINGS = [("escape", "cancel", "Keep the configuration")]

    def __init__(self, configuration_file: Path) -> None:
        super().__init__()
        self.configuration_file = configuration_file

    def compose(self) -> ComposeResult:
        yield Grid(
            Static(
                f"{self.configuration_file} already exists. Replace it with a new configuration?",
                id="confirm_question",
            ),
            Button("Overwrite", variant="error", id="confirm_overwrite"),
            Button("Keep", variant="primary", id="keep_configuration"),
            id="confirm_dialog",
        )

    @on(Button.Pressed, "#confirm_overwrite")
    def overwrite(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#keep_configuration")
    def action_cancel(self) -> None:
        self.dismiss(False)


class ForgeUI(App):
    BINDINGS = [("escape", "quit", "Quit application")]

    CSS_PATH = "main.tcss"

    PROJECT_TYPES = registry.project_types()

    def __init__(self):
        super().__init__()
        self.project_dir: Path | None = None
        self.project_subdirectory: Path | None = None
        self.project_name: str = ""
        self.project_type: str = ""
        self.init_submodules: bool = False
        self.init_repo: bool = False
        self.project: Project | None = None

    def compose(self) -> ComposeResult:
        self.theme = "nord"
        yield Header(show_clock=True)
        with Horizontal(id="footer-outer"):
            with Horizontal(id="footer-inner"):
                yield Footer()  # see tcss file for details
            yield Static("", id="status_text")
        with TabbedContent():
            with TabPane("Initial", id="initial_tab"):
                yield Grid(
                    FolderTree(Path.cwd().parent, "Parent_directory", classes="forge-elements", id="parent_directory"),
                    VerticalGroup(
                        Input(id="project_parent", placeholder="Parent directory", classes="forge-elements"),
                        Input(
                            id="project_subdirectory", placeholder="New project subdirectory", classes="forge-elements"
                        ),
                        Input(
                            id="project_name",
                            placeholder="Project name (optional)",
                            classes="forge-elements",
                            tooltip="If a different name than the project subdirectory is desired",
                        ),
                        Select.from_values(
                            ForgeUI.PROJECT_TYPES, prompt="Project type", classes="forge-elements", id="project_type"
                        ),
                    ),
                    VerticalGroup(
                        Checkbox("Initialize git repo", self.init_repo, id="init_repo"),
                        Checkbox("Initialize submodules", self.init_submodules, id="init_submodules"),
                        Button("Configure only", id="configure_only", classes="forge-buttons"),
                        Button("Generate only", id="generate_only", classes="forge-buttons"),
                        Button("Configure and generate", id="configure_and_generate", classes="forge-buttons"),
                    ),
                    id="layout",
                )
            with TabPane("Update", id="update_pane"):
                yield VerticalGroup(
                    Input(id="update_path", placeholder="Project directory", classes="forge-elements"),
                    Checkbox("Add new submodules", True, id="update_submodules"),
                    HorizontalGroup(
                        Button("Preview update", id="preview_update", classes="forge-buttons"),
                        Button("Update", id="update_project", classes="forge-buttons"),
                    ),
                )
            with TabPane("Log", id="log_pane"):
                for handler in logger.handlers:
                    if handler.name == "richHandler-tui":
                        yield handler.console  # type: ignore #(actual type "Console", expected type "Widget")

    @on(DirectoryTree.DirectorySelected)
    def get_project_directory(self, message: DirectoryTree.DirectorySelected) -> None:
        self.project_dir = message.path
        self.query_one("#project_parent", Input).value = str(self.project_dir.resolve())
        self.app.action_focus_next()

    # @on(Input.Blurred)  #TODO: What if you Tab away from the Input
    @on(Input.Submitted)
    def save_project_directories(self):
        self.project_dir = Path(self.query_one("#project_parent", Input).value)
        self.project_subdirectory = Path(self.query_one("#project_subdirectory", Input).value)
        self.project_name = self.query_one("#project_name", Input).value
        self.app.action_focus_next()

    @on(Select.Changed)
    def choose_project_type(self):
        self.project_type = self.query_one("#project_type", Select).value  # type: ignore
        checkbox = self.query_one("#init_submodules", Checkbox)
        checkbox.disabled = (
            self.project_type not in ForgeUI.PROJECT_TYPES
            or "vendor-submodules" not in registry.compose([self.project_type]).steps
        )

    @on(Checkbox.Changed)
    def get_git_options(self, event=Checkbox.Changed):
        if event.control.id == "init_repo":
            self.init_repo = self.query_one("#init_repo", Checkbox).value
        if event.control.id == "init_submodules":
            self.init_submodules = self.query_one("#init_submodules", Checkbox).value

    @on(Button.Pressed, "#configure_only, #generate_only, #configure_and_generate")
    def generate_forge_data(self, event: Button.Pressed) -> None:
        """Configure or generate the project; before a configuration replaces an existing forge.toml, ask."""
        self.save_project_directories()
        assert self.project_dir
        assert self.project_subdirectory
        project_path: Path = self.project_dir / self.project_subdirectory
        button = event.button.id
        configuration_file = project_path / FORGE_CONFIG
        if button == "generate_only" or not configuration_file.exists():
            self._configure_and_generate(project_path, button, force=False)
            return

        def answer(overwrite: bool | None) -> None:
            if overwrite:
                self._configure_and_generate(project_path, button, force=True)
            else:
                self.query_one("#status_text", Static).update(f"Kept {configuration_file}; nothing was changed.")

        self.push_screen(ConfirmOverwrite(configuration_file), answer)

    def _configure_and_generate(self, project_path: Path, button: str | None, force: bool) -> None:
        """Run the action of the pressed Initial tab button; force lets a configuration overwrite forge.toml."""
        options = forge.Options(git_init=self.init_repo, submodule_init=self.init_submodules, force=force)
        status = self.query_one("#status_text", Static)
        try:
            match button:
                case "configure_only":
                    self.project = forge.init(project_path, self.project_type, self.project_name, options)
                    status.update(f"Project configured at {project_path}.")
                    return
                case "generate_only":
                    self.project = forge.open_project(project_path)
                case "configure_and_generate":
                    self.project = forge.init(project_path, self.project_type, self.project_name, options)
                case _:
                    return
            run = forge.generate(self.project, options)
        except ForgeError as err:
            self._show_error(err)
            return
        self.query_one("#update_path", Input).value = str(project_path)
        self._report(run, f"Project successfully generated at {project_path}.")

    @on(Button.Pressed, "#preview_update, #update_project")
    def update_project(self, event: Button.Pressed) -> None:
        path_text = self.query_one("#update_path", Input).value
        if not path_text:
            self.query_one("#status_text", Static).update("Enter the project directory to update.")
            return
        project_path = Path(path_text)
        options = forge.Options(
            git_init=False,
            submodule_init=self.query_one("#update_submodules", Checkbox).value,
            dry_run=event.button.id == "preview_update",
        )
        try:
            self.project = forge.open_project(project_path)
            run = forge.update(self.project, options)
        except ForgeError as err:
            self._show_error(err)
            return
        if options.dry_run:
            self._report(run, f"Preview of the update of {project_path} is in the Log.")
        else:
            self._report(run, f"Project at {project_path} updated.")

    def _show_error(self, err: ForgeError) -> None:
        logger.error(err)
        self.query_one("#status_text", Static).update(str(err))

    def _report(self, run: forge.RunResult, success: str) -> None:
        """Log the changed settings and the result of each file, and show the outcome in the status line."""
        for message in run.setting_messages():
            logger.info(message)
        for r in run.files:
            logger.info(f"- {r}")
        if run.step_error:
            self._show_error(run.step_error)
        else:
            self.query_one("#status_text", Static).update(f"{success} See Log for details.")

    async def action_quit(self):
        self.exit()


def main():
    instance = ForgeUI()
    instance.run()


if __name__ == "__main__":
    main()
