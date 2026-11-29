import logging
from datetime import datetime
from pathlib import Path, PurePath

try:
    import tomllib
except ImportError:
    import tomli as tomllib  # type: ignore [no-redef, import-not-found] # for Python <3.11
from jinja2 import Environment, FileSystemLoader

from atheneum_forge.engine import config, files, render, steps

console_log = logging.getLogger("forge")


def test_logging():
    """Test for handler compatibility."""
    console_log.info("Testing info logging.")


def test_create_config():
    toml_str = """
static = [
  {from=".clang-format", to="."},
  {from=".gitignore", to="."},
]
template = [
  {from="CMakeLists.txt", to="."},
  {from="LICENSE.txt", to="."},
]
[template-parameters]
project_name = {type="str"}
start_year = {type="int:year", default="current_year()"}
version_major = {type="int:>=0", default=0}
version_minor = {type="int:>=0", default=1}
version_patch = {type="int:>=0", default=0}
use_app = {type="bool", default=false}
    """
    data = tomllib.loads(toml_str)
    actual = config.create_config_toml(data, "Atheneum")
    expected = """
project_name = "Atheneum"
# start_year = 2026
# use_app = false
# version_major = 0
# version_minor = 1
# version_patch = 0
# [[deps]]
# name = "" # <- name of the dependency; vendor/<name>
# git_url = "" # <- add the url used to checkout this repository
# git_checkout = "" # <- add the branch, sha, or tag to check out
# add_to_cmake = true # <- if true, add to CMakeLists.txt files
# link_library_spec = "" # <- how library should appear in target_link_library(.); if blank, use project name
    """.strip()

    assert expected == actual.strip()


def test_build_path():
    starting_dir = Path("/projects/example/data")
    path_str = "cmake/superstuff.cmake"
    actual = files.build_path(starting_dir, path_str)
    expected = {
        "path": Path("/projects/example/data/cmake/superstuff.cmake"),
        "glob": None,
    }
    assert actual == expected


def test_build_path_2():
    starting_dir = Path("/projects/example/data")
    path_str = "cmake/*.cmake"
    actual = files.build_path(starting_dir, path_str)
    expected = {
        "path": Path("/projects/example/data/cmake/"),
        "glob": "*.cmake",
    }
    assert actual == expected


def test_build_path_3():
    starting_dir = Path("/projects/example/data")
    path_str = "**/*.cpp"
    actual = files.build_path(starting_dir, path_str)
    expected = {"path": Path("/projects/example/data"), "glob": "**/*.cpp"}
    assert actual == expected


def test_merge_defaults_into_config():
    user_config = {
        "project_name": "bob",
        "start_year": 2022,
    }
    defaults = {
        "project_name": {"type": "str"},
        "start_year": {
            "type": "int:year",
            "default": "parameter:year",
        },
        "year": {
            "type": "int:year",
            "default": "current_year()",
        },
        "version_major": {
            "type": "int:>=0",
            "default": 0,
        },
        "version_minor": {
            "type": "int:>=0",
            "default": 1,
        },
        "version_patch": {
            "type": "int:>=0",
            "default": 0,
        },
        "use_app": {
            "type": "bool",
            "default": False,
        },
    }
    actual = config.merge_defaults_into_config(user_config, defaults)
    expected = {
        "project_name": "bob",
        "start_year": 2022,
        "year": datetime.now().year,
        "version_major": 0,
        "version_minor": 1,
        "version_patch": 0,
        "use_app": False,
    }
    assert actual == expected


def test_derive_default_param():
    actual = config.derive_default_parameter({}, "foo")
    expected = None
    assert actual == expected

    actual = config.derive_default_parameter({"foo": {}}, "foo")
    expected = None
    assert actual == expected

    actual = config.derive_default_parameter({"foo": {"default": "bar"}}, "foo")
    expected = "bar"
    assert actual == expected


def test_derived_default_takes_its_argument_from_the_configuration():
    defaults = {
        "package_name": {"type": "str", "default": "snake_case(project_name)"},
        "project_name": {"type": "str", "default": "fallback"},
    }
    assert config.derive_default_parameter(defaults, "package_name") == "fallback"
    merged = config.merge_defaults_into_config({"project_name": "My-Project.Name"}, defaults)
    assert merged["package_name"] == "my_project_name"


def test_derive_default_parameter_with_src_tree():
    all_files = {
        "README.md",
        "src/a.cpp",
        "src/b.cpp",
        "src/c.cpp",
        "src/hidden.h",
        "app/abc.cpp",
        "include/abc/abc.h",
    }
    defaults = {
        "files_src": {
            "type": "str:glob",
            "default": "src/[a-zA-Z]*.cpp",
        },
        "headers_public": {
            "type": "str:glob",
            "default": "include/*/*.h",
        },
    }
    actual = config.derive_default_parameter(defaults, "files_src", all_files)
    expected = [
        {"path": "src/a.cpp", "name": "a.cpp", "code_path": "src/a.cpp"},
        {"path": "src/b.cpp", "name": "b.cpp", "code_path": "src/b.cpp"},
        {"path": "src/c.cpp", "name": "c.cpp", "code_path": "src/c.cpp"},
    ]
    assert actual == expected

    actual = config.derive_default_parameter(defaults, "headers_public", all_files)
    expected = [
        {"path": "include/abc/abc.h", "name": "abc.h", "code_path": "abc/abc.h"},
    ]
    assert actual == expected


def test_setup_vendor():
    dir = "/Users/frodo-baggins/projects/test-project/"
    tgt_dir = Path(dir)
    config: dict = {}
    actual = steps.setup_vendor(config, tgt_dir, dry_run=True)
    expected: list = []
    assert actual == expected

    config = {
        "deps": [
            {
                "name": "CLI11",
                "git_url": "https://github.com/CLIUtils/CLI11.git",
                "git_checkout": "master",
            },
            {
                "name": "courier",
                "git_url": "https://github.com/bigladder/courier.git",
                "git_checkout": "main",
            },
            {
                "name": "toml11",
                "git_url": "https://github.com/ToruNiina/toml11.git",
                "git_checkout": "1234567",
            },
        ],
    }
    actual = steps.setup_vendor(config, tgt_dir, dry_run=True)
    expected = [
        {
            "dir": PurePath(dir),
            "cmds": [
                "git submodule add https://github.com/CLIUtils/CLI11.git vendor/CLI11",
                "cd vendor/CLI11 && git fetch && git checkout master && cd ../..",
                "git submodule add https://github.com/bigladder/courier.git vendor/courier",
                "cd vendor/courier && git fetch && git checkout main && cd ../..",
                "git submodule add https://github.com/ToruNiina/toml11.git vendor/toml11",
                "cd vendor/toml11 && git fetch && git checkout 1234567 && cd ../..",
            ],
        },
    ]
    assert len(actual) == len(expected)
    for idx in range(len(expected)):
        assert actual[idx]["dir"] == expected[idx]["dir"]
        assert len(actual[idx]["cmds"]) == len(expected[idx]["cmds"])  # type: ignore
        for ca, ce in zip(actual[idx]["cmds"], expected[idx]["cmds"]):  # type: ignore
            assert ca == ce
    assert actual == expected


def test_vendor_step_reports_folders_no_dependency_names(tmp_path, caplog, monkeypatch):
    monkeypatch.setattr(console_log, "propagate", True)
    (tmp_path / "vendor" / "fmt").mkdir(parents=True)
    (tmp_path / "vendor" / "old_library").mkdir()
    config = {"deps": [{"name": "fmt", "git_url": "u", "git_checkout": "main"}]}

    with caplog.at_level(logging.WARNING, logger="forge"):
        commands = steps.vendor_submodules(tmp_path, config)

    assert commands == []
    assert "old_library" in caplog.text
    assert "fmt" not in caplog.text


def test_render_copyright_template():
    year = datetime.now().year
    start_year = 2020
    name_of_copyright_holder = "Big Ladder Software"
    contact = "info@bigladdersoftware.com"
    SPDX_license_name = "BSD-3-Clause"
    params = {
        "year": year,
        "start_year": start_year,
        "name_of_copyright_holder": name_of_copyright_holder,
        "contact_email": contact,
        "SPDX_license_name": SPDX_license_name,
    }
    filename = Path("src/a.cpp")
    expected_copy = f"// SPDX-FileCopyrightText: © {start_year} {name_of_copyright_holder} <{contact}>\n// SPDX-License-Identifier: {SPDX_license_name}\n"  # noqa: E501
    environment = Environment(
        loader=FileSystemLoader(Path(__file__).parent.parent / "atheneum_forge", encoding="utf-8"),
        keep_trailing_newline=True,
    )
    actual = render.render_copyright_string(environment, params, filename)
    assert actual == expected_copy


def test_prepend_copyright(tmp_path):
    file_content = """
#include <iostream>
int main(void) {
  std::cout << "Hello, World!";
  return 0;
}
    """.strip()
    cpp_file = tmp_path / "test_prepend_copyright.cpp"
    cpp_file.write_text(file_content, encoding="utf-8")
    copyright_text = "// © Big Ladder Software\n"
    render.prepend_copyright_to_copy(cpp_file, copyright_text)
    actual = cpp_file.read_text(encoding="utf-8")
    expected = copyright_text + file_content
    assert actual == expected


def test_do_not_prepend_copyright(tmp_path):
    file_content = """
// © 2024 US
#include <iostream>
int main(void) {
  std::cout << "Hello, World!";
  return 0;
}
    """.strip()
    cpp_file = tmp_path / "test_prepend_copyright.cpp"
    cpp_file.write_text(file_content, encoding="utf-8")
    copyright_text = "// Copyright 2025 Big Ladder Software\n"
    render.prepend_copyright_to_copy(cpp_file, copyright_text)
    actual = cpp_file.read_text(encoding="utf-8")
    expected = file_content
    assert actual == expected


def test_template_marker_and_output_name():
    assert files.is_template(Path("README.md.j2"))
    assert files.output_name(Path("README.md.j2")) == "README.md"
    assert not files.is_template(Path("LICENSE.txt"))
    assert files.output_name(Path("LICENSE.txt")) == "LICENSE.txt"
