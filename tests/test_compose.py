"""Tests for resolving the layers a layer extends and combining their manifests."""

from pathlib import Path

import pytest

from atheneum_forge.engine import registry
from atheneum_forge.engine.errors import ManifestError
from atheneum_forge.project_factory import Project


def _layer(root: Path, name: str, manifest: str, files: dict[str, str] | None = None) -> Path:
    directory = root / name
    directory.mkdir(parents=True)
    (directory / "manifest.toml").write_text("manifest_version = 1\n" + manifest, encoding="utf-8")
    for relative, text in (files or {}).items():
        (directory / relative).write_text(text, encoding="utf-8")
    return directory


@pytest.fixture
def layers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A search path holding a base mix-in and two layers that extend it, which the registry searches."""
    root = tmp_path / "layers"
    _layer(
        root,
        "base",
        'mix_in = true\nsteps = ["git-init"]\nfiles = [{from="LICENSE.txt", to="."}]\n'
        '[template-parameters]\nholder = {type="str", default="Base"}\nuse_extra = {type="bool", default=false}\n',
        {"LICENSE.txt": "license\n"},
    )
    _layer(
        root,
        "alpha",
        'extends = ["base"]\nsteps = ["git-init", "pre-commit-uv"]\n'
        'files = [{from="README.md.j2", to="."}, {from="extra.txt", to="extra", if="use_extra"}]\n'
        '[template-parameters]\nholder = {type="str", default="Alpha"}\n',
        {"README.md.j2": "alpha {{ holder }}\n", "extra.txt": "extra\n"},
    )
    _layer(
        root,
        "beta",
        'extends = ["base"]\nfiles = [{from="README.md.j2", to="."}]\n',
        {"README.md.j2": "beta\n"},
    )
    monkeypatch.setattr(registry, "SEARCH_PATHS", (root,))
    return root


def test_layers_come_after_the_layers_they_extend_and_appear_once(layers):
    _layer(layers, "both", 'extends = ["alpha", "beta"]\nfiles = [{from="README.md.j2", to=".", override=true}]\n',
           {"README.md.j2": "both\n"})  # fmt: skip
    assert [layer.name for layer in registry.resolve_layers(["both"])] == ["base", "alpha", "beta", "both"]


def test_project_types_leave_out_mix_ins(layers):
    assert registry.project_types() == ["alpha", "beta"]


def test_combined_manifest_takes_later_defaults_and_each_step_once(layers):
    manifest = registry.compose(["alpha"])
    assert manifest.parameters["holder"]["default"] == "Alpha"
    assert manifest.steps == ["git-init", "pre-commit-uv"]
    assert [d.source for d in manifest.files] == ["LICENSE.txt", "README.md.j2", "extra.txt"]


def test_layer_may_refer_to_parameters_of_the_layers_it_extends(layers):
    assert registry.layer_manifest("alpha").files[1].condition == "use_extra"


def test_later_layer_cannot_change_a_parameter_type(layers):
    _layer(layers, "gamma", 'extends = ["base"]\n[template-parameters]\nholder = {type="int", default=1}\n')
    with pytest.raises(ManifestError, match=r"gamma.manifest\.toml: template-parameters\.holder\.type"):
        registry.compose(["gamma"])


def test_layers_generating_the_same_file_must_override(layers):
    _layer(layers, "both", 'extends = ["alpha", "beta"]\n')
    with pytest.raises(ManifestError, match=r"beta.manifest\.toml: files\[0\]: generates README\.md.*override"):
        registry.compose(["both"])


def test_override_must_replace_an_earlier_file(layers):
    _layer(layers, "gamma", 'extends = ["base"]\nfiles = [{from="notes.txt", to=".", override=true}]\n',
           {"notes.txt": "notes\n"})  # fmt: skip
    with pytest.raises(ManifestError, match=r"files\[0\]\.override: is set, but no earlier layer"):
        registry.compose(["gamma"])


@pytest.mark.parametrize(
    "manifest, problem",
    [
        ('extends = ["gamma"]\n', "forms a cycle"),
        ('extends = ["cobol"]\n', "names 'cobol', which is not a layer"),
    ],
)
def test_extends_names_existing_layers_without_cycles(layers, manifest, problem):
    _layer(layers, "gamma", manifest)
    with pytest.raises(ManifestError, match=problem):
        registry.compose(["gamma"])


def test_generated_project_uses_the_overriding_file_and_each_layers_templates(layers, tmp_path):
    _layer(layers, "both", 'extends = ["alpha", "beta"]\nfiles = [{from="README.md.j2", to=".", override=true}]\n',
           {"README.md.j2": "both {{ holder }}\n"})  # fmt: skip
    project_dir = tmp_path / "demo"

    Project.create(project_dir, "both", "demo").generate()

    assert (project_dir / "README.md").read_text(encoding="utf-8") == "both Alpha\n"
    assert (project_dir / "LICENSE.txt").read_text(encoding="utf-8") == "license\n"
    assert not (project_dir / "extra").exists()
