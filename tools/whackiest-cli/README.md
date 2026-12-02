# wHACKiest CLI

A small, dependency-free Python package that adds reviewed commit-message suggestions and a project-specific README workflow to any GitHub repository.

It implements wHACKiest Brownie Challenge 1. Its nine exact prefixes are:

| Prefix | Purpose |
| --- | --- |
| `whack` | New features |
| `unbreak` | Bug fixes |
| `polish` | UI/UX improvements |
| `brainwave` | AI/ML implementations |
| `experiment` | Experiments and prototypes |
| `blueprint` | Architecture and refactoring |
| `scribble` | Documentation |
| `tune` | Performance improvements |
| `checkpoint` | Testing and validation |

## Install in a target repository

From the root of the Git repository, install this package once and run its initializer:

```sh
python3 -m pip install /path/to/whackiest-integration-package
whackiest init
```

For a one-command setup from a Git checkout, uv can run the installer directly:

```sh
uvx --from /path/to/whackiest-integration-package whackiest init
```

After publishing the package, replace the local path with its Git URL, for example `uvx --from git+https://github.com/OWNER/REPOSITORY.git whackiest init`. The hook reuses the Python environment used for setup; reinstall if that tool environment is later removed.

Or, with pipx:

```sh
pipx install /path/to/whackiest-integration-package
whackiest init
```

If this package has been published to a Git hosting service, pipx can install directly from its repository URL. For uv users, `uv tool install <package-or-repository>` is the persistent install; `uvx` is useful for a one-off run but the installed hook must still be able to invoke the package afterward.

The initializer adds two Git hooks and installs:

- `.github/workflows/whackiest-readme.yml`
- `.github/scripts/whackiest-readme.py`

Existing workflow and generator files are left intact. Existing prepare-commit-msg and commit-msg hooks are backed up as `*.whackiest-backup` and called by the wHACKiest wrappers.

## Commit-message flow

Stage your changes and run `git commit`. The prepare-commit-msg hook reads the staged diff, suggests a subject such as `whack: add account recovery`, and adds a commented review note. Git opens the normal commit editor so the developer can edit and approve the suggestion. A weak or mixed classification is called out in the comments, with candidate categories shown when available. The commit-msg hook requires one of the nine exact prefixes and a non-empty description.

Explicit messages supplied with `git commit -m` are kept. They must use the documented prefix format. To inspect classification without committing:

```sh
whackiest classify /tmp/commit-message
```

The argument is Git's commit message file. The command fills it with a suggestion only when it is blank; a supplied message is preserved. To check a message: `whackiest validate /tmp/commit-message`.

## README automation

The GitHub Actions workflow runs on repository pushes and can also be started manually. It reads an optional `HACKATHON_PROBLEM_STATEMENT.md`, project manifests, README content, and source file names to infer the project purpose, category, and technologies. It maintains a marked section in `README.md` and preserves all content outside that section. The generated sections are tailored for AI/ML, fintech, web applications, developer tools, or other software projects.

For reliable project-specific descriptions, add the challenge brief or product summary in `HACKATHON_PROBLEM_STATEMENT.md`. Review the generated README after the first run and edit installation, test, and usage instructions to match the project.

The workflow uses the built-in `GITHUB_TOKEN`, requests only `contents: write`, and does not call an AI service, read repository secrets, or require an API key. The repository must allow the workflow token to push to the target branch; branch protection may require a different review-based workflow. README-only pushes are ignored to avoid loops.

## Demo and tests

Run the test suite from this package directory:

```sh
python3 -m unittest discover -s tests -v
sh demo.sh
```

Python 3.9 or later and Git are required. GitHub Actions requires permission for the workflow token to update README.md. Heuristic commit classification can be wrong; the editor review and exact-prefix validation are intentional safeguards.
