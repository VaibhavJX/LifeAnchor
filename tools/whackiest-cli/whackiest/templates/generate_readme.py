#!/usr/bin/env python3
"""Dependency-free, deterministic README section generator for GitHub Actions."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Optional

START = "<!-- wHACKiest:generated:start -->"
END = "<!-- wHACKiest:generated:end -->"
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", ".next"}
SKIP_NAMES = {"id_rsa", "id_ed25519"}
TEXT_EXTS = {".md", ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".swift", ".rb", ".php", ".toml", ".yaml", ".yml", ".json", ".html", ".css"}


def files(root: Path):
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if (
            any(part in SKIP_DIRS for part in relative.parts)
            or "whackiest-cli" in relative.parts
            or any(part.lower().startswith((".env", ".secret")) for part in relative.parts)
            or path.name.lower() in SKIP_NAMES
            or "secret" in path.name.lower()
        ):
            continue
        if path.is_file():
            yield path


def read_safe(path: Path) -> str:
    if path.suffix.lower() not in TEXT_EXTS or path.stat().st_size > 120_000:
        return ""
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def infer(root: Path, statement_path: Optional[Path] = Path("HACKATHON_PROBLEM_STATEMENT.md")) -> dict:
    paths = list(files(root))
    corpus_parts = []
    statement_text = ""
    if statement_path:
        resolved = statement_path if statement_path.is_absolute() else root / statement_path
        if resolved.exists():
            statement_text = resolved.read_text(encoding="utf-8", errors="ignore")[:20_000]
            corpus_parts.append(statement_text)
    for path in paths:
        if path.name.lower() in {"readme.md", "pyproject.toml", "package.json", "cargo.toml", "go.mod", "requirements.txt"}:
            corpus_parts.append(read_safe(path))
    corpus_parts.extend(str(p.relative_to(root)) for p in paths)
    corpus = "\n".join(corpus_parts).lower()
    name = root.name
    package_json = root / "package.json"
    pyproject = root / "pyproject.toml"
    if package_json.exists():
        try:
            name = json.loads(package_json.read_text(encoding="utf-8")).get("name") or name
        except (OSError, ValueError):
            pass
    if pyproject.exists():
        text = read_safe(pyproject)
        match = re.search(r'(?m)^name\s*=\s*["\']([^"\']+)', text)
        if match:
            name = match.group(1)
    tech = []
    for marker, label in (("package.json", "Node.js"), ("pyproject.toml", "Python"), ("go.mod", "Go"), ("cargo.toml", "Rust"), ("requirements.txt", "Python"), ("dockerfile", "Docker"), (".github/workflows", "GitHub Actions")):
        if marker in corpus or marker in " ".join(str(p.relative_to(root)).lower() for p in paths):
            if label not in tech:
                tech.append(label)
    category_rules = (
        (("fintech", "finance", "payment", "transaction"), "Fintech"),
        (("model", "dataset", "machine learning", "prediction", "inference", "ai/ml"), "AI/ML"),
        (("web app", "website", "frontend", "dashboard", "react", "next.js"), "Web application"),
        (("cli", "command line", "developer tool", "integration", "sdk"), "Developer tool"),
    )
    category_corpus = statement_text.lower() or corpus
    category = next((label for words, label in category_rules if any(word in category_corpus for word in words)), None)
    if category is None and statement_text:
        category = next((label for words, label in category_rules if any(word in corpus for word in words)), None)
    category = category or "Software project"
    statement = re.sub(r"\s+", " ", corpus_parts[0] if statement_path and corpus_parts else "")
    summary = statement.strip()
    if len(summary) > 360:
        summary = summary[:357].rsplit(" ", 1)[0].rstrip() + "..."
    if not summary:
        summary = f"{name} is a {category.lower()}. This overview is inferred from repository files; add HACKATHON_PROBLEM_STATEMENT.md for a more precise project description."
    setup_commands = []
    scripts = {}
    if (root / "pyproject.toml").exists():
        setup_commands.append("python -m pip install -e .")
    elif (root / "requirements.txt").exists():
        setup_commands.append("python -m pip install -r requirements.txt")
    if (root / "run.py").exists():
        setup_commands.append("python run.py")
    elif package_json.exists():
        try:
            scripts = json.loads(package_json.read_text(encoding="utf-8")).get("scripts", {})
        except (OSError, ValueError):
            scripts = {}
        if "dev" in scripts:
            setup_commands.append("npm run dev")
        elif "start" in scripts:
            setup_commands.append("npm start")
    test_command = None
    if (root / "tests").is_dir() and "Python" in tech:
        test_command = "python -m unittest discover -s tests -v"
    elif "test" in scripts:
        test_command = "npm test"
    return {
        "name": name, "category": category, "tech": tech, "summary": summary,
        "paths": paths, "corpus": corpus, "setup_commands": setup_commands,
        "test_command": test_command,
    }


def render(info: dict) -> str:
    lines = [
        START, f"## About {info['name']}", "", info["summary"], "",
        "## Project category", "", info["category"], "",
    ]
    sections = {
        "AI/ML": ("### Models and data", "Document model purpose, input data, preprocessing, and any dataset licensing here.", "### Evaluation", "Describe evaluation metrics, validation splits, and known limitations."),
        "Fintech": ("### Financial use case", "Describe the financial workflow and the users it supports.", "### Transaction safety", "Document authorization, validation, reconciliation, and security controls."),
        "Web application": ("### Features", "Describe the main user-facing workflows and pages.", "### Architecture", "Explain the client, server, and data flow."),
        "Developer tool": ("### Commands and integrations", "List the commands, options, and integrations this tool provides.", "### Usage", "Add a short example for the primary workflow."),
        "Software project": ("### Features", "Describe the core capabilities and intended users.", "### Architecture", "Summarize the main components and how they work together."),
    }
    a, at, b, bt = sections[info["category"]]
    lines.extend([a, "", at, "", b, "", bt, ""])
    if info["tech"]:
        lines.extend(["## Technologies", "", ", ".join(info["tech"]), ""])
    lines.extend(["## Getting started", ""])
    if info["setup_commands"]:
        lines.extend([chr(96) * 3 + "sh", *info["setup_commands"], chr(96) * 3, ""])
    else:
        lines.extend(["See the project-specific installation and run instructions above or in the existing documentation.", ""])
    lines.extend(["## Development and testing", ""])
    if info["test_command"]:
        lines.extend([chr(96) * 3 + "sh", info["test_command"], chr(96) * 3, ""])
    else:
        lines.extend(["See the project documentation for the available validation steps.", ""])
    lines.append(END)
    return "\n".join(lines)


def update_readme(root: Path, statement_path: Optional[Path] = Path("HACKATHON_PROBLEM_STATEMENT.md")) -> Path:
    target = root / "README.md"
    existing = target.read_text(encoding="utf-8") if target.exists() else ""
    generated = render(infer(root, statement_path))
    if START in existing and END in existing:
        before, rest = existing.split(START, 1)
        _, after = rest.split(END, 1)
        combined = before.rstrip() + "\n\n" + generated + after
    else:
        combined = existing.rstrip()
        if combined:
            combined += "\n\n"
        combined += generated + "\n"
    target.write_text(combined, encoding="utf-8")
    return target


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--statement", type=Path, default=Path("HACKATHON_PROBLEM_STATEMENT.md"))
    args = parser.parse_args()
    target = update_readme(args.root.resolve(), args.statement)
    print(f"Updated managed README section in {target}")


if __name__ == "__main__":
    main()
