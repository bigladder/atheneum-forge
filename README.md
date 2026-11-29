# Atheneum Forge

This project is a boiler-plate generator.
In contrast to a static template, the main ideas of the project are to:

- not only be able to generate a "scaffolding" for a new (or existing) project
- but **ALSO** be able to keep that "scaffolding" up-to-date based on an authoratative source
- and also automate several project-level tasks such as:
    - version updating
    - checking submodules (fmt, google test, courier) to see if there are newer versions and automating their update
    - adding copyright headers
    - automating the addition of "include guards" (for C++)


## Usage

### From Github
Atheneum-forge can be run as an executable directly from Github, with the [uv dependency manager](https://docs.astral.sh/uv/getting-started/installation/):

```
> uvx --from git+https://github.com/bigladder/atheneum-forge.git forge-cli init . <project_name> --type <cpp | python>
```
or
```
> uvx --from git+https://github.com/bigladder/atheneum-forge.git forge
```

### From a clone
The atheneum-forge tool can be used directly from the repository directory, or built into a package.The project is managed with the uv depenency manager; to build, simply use command "uv build" from the atheneum-forge top directory.

Installing the atheneum-forge package will provide two command-line tools: a TUI (text user interface) and a command-line-app.

* _forge-cli_ allows the user to view all project-generation functionality at a glance;

* _forge_ can be called with arguments to implement one piece of functionality at a time (_forge --help_).

Project generation consists of two steps, which may be combined. First, a configuration file is generated (forge.toml), which contains default settings such as the project name and type. If more detailed defaults are desired, the _forge.toml_ file contains project-relevant settings that can be activated by removing the comment character. The project-generation step will automatically import these settings to populate project files (primarily support and build files).

An existing project is kept current with two more commands. _forge-cli config set <path> <parameter>=<value> ..._ changes settings in _forge.toml_, and refuses a parameter the project type does not define or a value of the wrong type. _forge-cli update <path>_ regenerates the project files from _forge.toml_ and the current templates, and adds any dependency that is new to the configuration as a git submodule. The _generate_ and _update_ commands both accept _--dry-run_, which lists the action planned for each file without writing anything. A command that fails exits with code 1. The _init_ command refuses to replace an existing _forge.toml_ without _--force_, and the text interface asks before replacing one.

_forge.toml_ names the project type with _project_type_. To add mix-in layers, replace that line with a list that names the project type first and the mix-ins after it, such as `layers = ["cpp", "<mix-in>"]`. Mix-ins may be added or removed later; the files of a removed mix-in are reported as no longer generated.

>**Note**
>
>On some Windows PCs, the forge TUI may render with unexpected characters. For a cleaner experience, download and [install](https://support.microsoft.com/en-us/office/add-a-font-b7c5f17c-4426-4b53-967f-455339c564c1) a [Nerd Font](https://www.nerdfonts.com/font-downloads) (such as FiraCode).

### As a Python package

_atheneum-forge_ may be imported as a package dependency directly from git. Include atheneum-forge in your pyproject.toml dependencies list, and set the source as below:
```
[tool.uv.sources]
atheneum-forge = { git = "https://github.com/bigladder/atheneum-forge" }
```

In your code,

    from atheneum_forge import forge, project_factory

to use the public interface.

## For developers

For each language to be supported by a project template, the _languages_ directory contains a <language_name> entry. Currently C++ and Python are supported. Every folder of _languages_ that holds a _manifest.toml_ is a layer named after the folder. A layer that is not a mix-in is a project type; the command-line tool and the text interface list the project types they find there, so adding a language needs no code change. The C++ and Python layers both extend the _base_ mix-in, which holds the license file and the parameters every project shares: the description, start year, copyright holder, contact email, license name, and version. The _cpp-python_ layer is an example of a project type that extends two others: it generates a C++ library and a Python package side by side, and overrides the _README.md_ and _.gitignore_ that both layers generate. Each language pack consists of three conceptual pieces:

**Project directory tree**

The canonical folder structure for open-source projects, with any standard, non-customizable files that are simply copied into a new project.

**Templates**:

Files within the folder structure that must be customized (e.g. with the project name) are stored as Jinja templates with a .j2 extension. These are rendered using default parameter values before being copied into a new project.

**manifest.toml**: provides parameters and indications of how files in the template repository should be used

The manifest is a complete description of every file that comprises a project scaffold. It is validated when it is loaded, and errors name the manifest file and the key. Its sections are:
* _manifest_version_: the version of the manifest format, currently 1
* _extends_: a list of the layers whose manifests come before this one. Their parameters may be named in this manifest.
* _mix_in_: true for a layer that adds to a project type and is not a project type itself
* _files_: a list of files or directories to generate. Each entry names a source path (`from`, which may end in a glob) and a target directory (`to`, in which `{{ parameter }}` is replaced by that parameter's value). A source whose name ends in `.j2` is rendered as a Jinja template and loses the `.j2` suffix; other files are copied. Optional keys are `oname` (a different output name), `mode` (who owns the generated file, described below), `add_owner_copyright` (prepend the copyright header), `if` (the name of a bool parameter that must be true for the file to be generated), and `override` (replace the file that an earlier layer generates at the same path).
* _template-parameters_: a list of substitution parameters for the templates. A default may be a value, another parameter's default (`parameter:<name>`), or a derivation: `current_year()`, or `snake_case(<parameter>)`, which lower-cases the parameter's value and joins its words with underscores.
* _deps_: a set of dictionaries describing submodule dependencies
* _steps_: the built-in steps to run after files are generated, in order. `git-init` creates a git repository with an initial commit, and `pre-commit-uv` installs the pre-commit hooks; both run only when a project is initialized with the git option. `vendor-submodules` runs on every run, including updates, when the submodule option is set: it adds each dependency in _deps_ that is not yet present as a git submodule under _vendor/_, and warns about folders in _vendor/_ that no dependency names.

The `mode` of a file sets what happens when forge runs again on an existing project:
* `merge` (the default): new content is merged into the existing file with the merge strategy for its file type. If the merge changes the file, its previous content is first copied to _.forge/backup/_ in the project.
* `managed`: forge owns the file and overwrites it. If the file was edited since the last run, or the project has no record of the last run, its previous content is first copied to _.forge/backup/_ in the project and the edit is reported.
* `onetime`: the file is created once and then belongs to the project; forge never changes it again. When the current settings would generate different content, forge reports the file as outdated.

After each run that writes files, forge keeps a record of the run in _.forge/record.toml_: the forge version, the layer, the settings, and a hash (a short fingerprint of the content) of each generated file. The next run compares against the record to report changed settings, edited managed files, outdated one-time files, and files that the current settings no longer generate. Files that are no longer generated are left in place and reported on every run until they are deleted. forge refuses to run when _project_name_ or the project type differs from the record, since it cannot rename a project or change its type; deleting the record makes forge treat the project as new. The record belongs in version control with the project; _.forge/backup/_ does not.

The merge strategy and the line-comment characters for each file suffix are shared by every language, in _atheneum_forge/file-types.toml_.

A project's layers are combined in order, each after the layers it extends and each once. A later layer may change the default of a parameter that an earlier layer declares, but not its type. Steps are combined in order, each once, and a later layer's dependency replaces an earlier one of the same name. When several layers generate the same file, the last of them must set `override`; this is how a layer that extends two others settles the files they both generate. Each template is read from its own layer.

This repository is itself a project of the Python layer. Its _forge.toml_ sets `version_from_git_tags = true`, so the version comes from git tags, and skips the files the repository maintains by hand, whose comments and formatting a merge would drop. To update the repository from its own layer, run _uv run forge-cli update ._ from the top directory.


TODO: Format of manifest, to/from options, extra keywords


## Reference

Poetry and Helix -- how to bring the Helix editor into context with a Python app being developed
https://blog.jorisl.nl/helix_python_lsp/
