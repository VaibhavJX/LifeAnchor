"""Command line installer for wHACKiest."""
from __future__ import annotations

import argparse
import importlib.resources as resources
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from typing import Optional

from . import classifier


def git_root() -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise RuntimeError("Run 'whackiest init' from inside a Git repository.")
    return Path(result.stdout.strip())


def git_path(root: Path, name: str) -> Path:
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--git-path", name],
        text=True, stdout=subprocess.PIPE, check=True,
    )
    path = Path(result.stdout.strip())
    return path if path.is_absolute() else root / path


def copy_resource(resource, destination: Path) -> bool:
    if destination.exists():
        print(f"Preserved existing file: {destination}")
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(resource.read_bytes())
    return True


def install_hook(root: Path) -> Path:
    hooks_dir = git_path(root, "hooks")
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook = hooks_dir / "prepare-commit-msg"
    backup = hooks_dir / "prepare-commit-msg.whackiest-backup"
    if hook.exists() and not backup.exists():
        shutil.copy2(hook, backup)
    hook.write_text(
        "#!/bin/sh\n"
        "# wHACKiest: suggest a staged-diff message before Git opens its editor.\n"
        f"backup=\"{backup}\"\n"
        "if [ -x \"$backup\" ]; then \"$backup\" \"$@\" || exit $?; fi\n"
        "if [ \"$2\" = message ] || [ \"$2\" = merge ] || [ \"$2\" = squash ]; then\n"
        "  exit 0\n"
        "fi\n"
        f"if [ \"$2\" = template ]; then WHACKIEST_FORCE_SUGGESTION=1 \"{sys.executable}\" -m whackiest.cli classify \"$1\"; exit $?; fi\n"
        f"if [ -x \"{sys.executable}\" ]; then\n"
        f"  \"{sys.executable}\" -m whackiest.cli classify \"$1\"\n"
        "else\n"
        "  whackiest classify \"$1\"\n"
        "fi\n",
        encoding="utf-8",
    )
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    commit_hook = hooks_dir / "commit-msg"
    commit_backup = hooks_dir / "commit-msg.whackiest-backup"
    if commit_hook.exists() and not commit_backup.exists():
        shutil.copy2(commit_hook, commit_backup)
    commit_hook.write_text(
        "#!/bin/sh\n"
        "# wHACKiest: require one of the nine documented prefixes.\n"
        f"backup=\"{commit_backup}\"\n"
        "if [ -x \"$backup\" ]; then \"$backup\" \"$@\" || exit $?; fi\n"
        f"exec \"{sys.executable}\" -m whackiest.cli validate \"$1\"\n",
        encoding="utf-8",
    )
    commit_hook.chmod(commit_hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return hook


def init_repo() -> int:
    root = git_root()
    hook = install_hook(root)
    package = resources.files("whackiest").joinpath("templates")
    workflow = root / ".github" / "workflows" / "whackiest-readme.yml"
    generator = root / ".github" / "scripts" / "whackiest-readme.py"
    copied = (
        copy_resource(package.joinpath("whackiest-readme.yml"), workflow),
        copy_resource(package.joinpath("generate_readme.py"), generator),
    )
    if copied[1]:
        generator.chmod(generator.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"Installed commit message helper: {hook}")
    print(f"Workflow: {workflow}")
    print(f"Generator: {generator}")
    print("The installer preserves existing workflow files and chains any backed-up commit hooks.")
    print("Optional: add your project brief to HACKATHON_PROBLEM_STATEMENT.md.")
    print("No API keys or repository secrets are needed.")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="whackiest", description="wHACKiest repository integration")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Install the commit helper and README workflow into this Git repository")
    classify_parser = commands.add_parser("classify", help="Suggest a commit message from staged changes")
    classify_parser.add_argument("commit_file", help="Git commit message file passed by prepare-commit-msg")
    validate_parser = commands.add_parser("validate", help="Check that a message starts with a valid category prefix")
    validate_parser.add_argument("commit_file")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            return init_repo()
        message_file = Path(args.commit_file)
        if args.command == "validate":
            message = Path(args.commit_file).read_text(encoding="utf-8")
            if not classifier.valid_message(message):
                print("wHACKiest: message must use an exact category prefix followed by a description.", file=sys.stderr)
                return 1
            return 0
        subject, notes = classifier.suggestion(classifier.staged_text())
        message = message_file.read_text(encoding="utf-8") if message_file.exists() else ""
        force = os.environ.get("WHACKIEST_FORCE_SUGGESTION") == "1"
        if force or not message.strip() or all(line.startswith("#") for line in message.splitlines()):
            prepared = subject + "\n\n" + notes + "\n"
            if force and message.strip():
                prepared += "\n" + message
            message_file.write_text(prepared, encoding="utf-8")
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"wHACKiest: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
