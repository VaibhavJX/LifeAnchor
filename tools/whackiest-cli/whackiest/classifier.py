#!/usr/bin/env python3
"""Classify staged Git changes and prepare a human-reviewed commit message."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

CATEGORIES = {
    "whack": ("New features", ("feature", "implement", "add ", "add_", "create", "support", "endpoint", "login", "workflow")),
    "unbreak": ("Bug fixes", ("fix", "bug", "error", "crash", "issue", "timeout", "correct", "resolve")),
    "polish": ("UI/UX improvements", ("ui", "ux", "layout", "style", "visual", "design", "accessibility", "responsive")),
    "brainwave": ("AI/ML implementations", ("ai", "ml", "model", "prediction", "inference", "embedding", "training", "dataset")),
    "experiment": ("Experiments and prototypes", ("experiment", "prototype", "spike", "proof of concept", "poc", "trial")),
    "blueprint": ("Architecture and refactoring", ("architecture", "refactor", "restructure", "module", "migration", "abstraction", "decouple")),
    "scribble": ("Documentation", ("docs", "documentation", "readme", "guide", "comment", "tutorial")),
    "tune": ("Performance improvements", ("performance", "optimiz", "faster", "cache", "latency", "memory", "throughput")),
    "checkpoint": ("Testing and validation", ("test", "testing", "spec", "validation", "assert", "coverage", "ci")),
}

PREFIX_RE = re.compile(r"^(whack|unbreak|polish|brainwave|experiment|blueprint|scribble|tune|checkpoint):\s+\S", re.I)


def git(*args: str, check: bool = True) -> str:
    p = subprocess.run(["git", *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and p.returncode:
        raise RuntimeError(p.stderr.strip() or "Git command failed")
    return p.stdout


def staged_text() -> str:
    names = git("diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines()
    parts: list[str] = []
    for name in names:
        parts.append("FILE " + name)
        patch = git("diff", "--cached", "--no-ext-diff", "--unified=0", "--", name)
        parts.extend("+" + line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
        parts.extend("-" + line[1:] for line in patch.splitlines() if line.startswith("-") and not line.startswith("---"))
    return "\n".join(parts)


def classify(text: str) -> tuple[str, list[tuple[str, int]], bool]:
    normalized = text.lower()
    scores: dict[str, int] = defaultdict(int)
    for prefix, (_, terms) in CATEGORIES.items():
        for term in terms:
            if len(term.strip()) <= 2:
                count = len(re.findall(r"(?<![a-z0-9])" + re.escape(term.strip()) + r"(?![a-z0-9])", normalized))
            else:
                count = normalized.count(term)
            scores[prefix] += min(count, 3)
    ranked = sorted(scores.items(), key=lambda item: (-item[1], list(CATEGORIES).index(item[0])))
    positive = [(name, score) for name, score in ranked if score]
    if not positive:
        return "checkpoint", [], True
    best, score = positive[0]
    runner_up = positive[1][1] if len(positive) > 1 else 0
    ambiguous = (score < 2) or (runner_up and score - runner_up <= 1)
    return best, positive, bool(ambiguous)


def suggestion(text: str) -> tuple[str, str]:
    prefix, ranked, ambiguous = classify(text)
    candidates = re.findall(r"(?m)^\+([^+].*)$", text)
    words = re.sub(r"[^a-zA-Z0-9 ]", " ", " ".join(candidates[:5])).split()
    stop = {"the", "and", "with", "from", "this", "that", "for", "const", "return", "import"}
    detail = " ".join(word.lower() for word in words if word.lower() not in stop)[:68].strip()
    if ambiguous:
        detail = "review staged changes and confirm category" + (f" ({detail})" if detail else "")
    elif not detail:
        detail = f"update {CATEGORIES[prefix][0].lower()} changes"
    subject = f"{prefix}: {detail}"
    notes = ["Suggested by wHACKiest; review and edit the subject before approving this commit."]
    if ambiguous:
        options = ", ".join(f"{name} ({score})" for name, score in ranked[:4]) or "no clear signal"
        notes.append(f"Ambiguous or weak signal. Consider: {options}. Save the chosen exact prefix before committing.")
    elif len(ranked) > 1:
        notes.append("Mixed changes detected. If this commit spans categories, choose the primary category or split the commit.")
    return subject, "\n".join("# " + line for line in notes)


def valid_message(message: str) -> bool:
    first = next((line.strip() for line in message.splitlines() if line.strip() and not line.startswith("#")), "")
    return bool(PREFIX_RE.match(first))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("prepare", "validate", "classify"))
    parser.add_argument("message_file", nargs="?")
    args = parser.parse_args()
    if args.command == "classify":
        prefix, ranked, ambiguous = classify(staged_text())
        print(f"{prefix}\tambiguous={str(ambiguous).lower()}\t" + ",".join(f"{p}:{s}" for p, s in ranked))
        return 0
    if not args.message_file:
        parser.error("message_file is required for prepare and validate")
    msg_path = Path(args.message_file)
    message = msg_path.read_text(encoding="utf-8") if msg_path.exists() else ""
    if args.command == "prepare":
        force = os.environ.get("WHACKIEST_FORCE_SUGGESTION") == "1"
        if force or not message.strip() or all(
            line.startswith("#") for line in message.splitlines()
        ):
            subject, notes = suggestion(staged_text())
            prepared = subject + "\n\n" + notes + "\n"
            if force and message.strip():
                prepared += "\n" + message
            msg_path.write_text(prepared, encoding="utf-8")
        return 0
    if not valid_message(message):
        print("wHACKiest: commit message must start with one exact prefix and a description:", file=sys.stderr)
        print("  " + ", ".join(CATEGORIES), file=sys.stderr)
        print("Edit the message in Git's editor, or pass a valid message with -m.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"wHACKiest: {exc}", file=sys.stderr)
        raise SystemExit(1)
