import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from whackiest import classifier
from whackiest.cli import init_repo

GENERATOR_PATH = ROOT / "whackiest" / "templates" / "generate_readme.py"
spec = importlib.util.spec_from_file_location("readme_generator", GENERATOR_PATH)
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)


class ClassifierTests(unittest.TestCase):
    def test_all_nine_prefixes_are_exact_and_validated(self):
        expected = set(classifier.CATEGORIES)
        self.assertEqual(expected, {
            "whack", "unbreak", "polish", "brainwave", "experiment",
            "blueprint", "scribble", "tune", "checkpoint",
        })
        for prefix in expected:
            self.assertTrue(classifier.valid_message(f"{prefix}: make a meaningful change"))
        self.assertFalse(classifier.valid_message("feature: add login"))
        self.assertFalse(classifier.valid_message("whack:"))

    def test_classifies_clear_examples(self):
        samples = {
            "add feature support for oauth login": "whack",
            "fix bug causing request timeout": "unbreak",
            "improve responsive UI dashboard layout": "polish",
            "train prediction model on dataset": "brainwave",
            "build prototype experiment spike": "experiment",
            "refactor architecture migration module": "blueprint",
            "update documentation readme guide": "scribble",
            "optimize performance cache latency": "tune",
            "add testing validation coverage": "checkpoint",
        }
        for text, expected in samples.items():
            with self.subTest(text=text):
                prefix, _, ambiguous = classifier.classify(text)
                self.assertEqual(expected, prefix)
                self.assertFalse(ambiguous)

    def test_weak_and_mixed_changes_are_flagged_for_review(self):
        self.assertTrue(classifier.classify("change file")[2])
        subject, notes = classifier.suggestion("FILE src/a.py\n+change value")
        self.assertTrue(subject.startswith("checkpoint: review staged changes"))
        self.assertIn("Ambiguous", notes)


class ReadmeTests(unittest.TestCase):
    def test_tailors_section_and_preserves_existing_document(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "package.json").write_text('{"name":"ledger-ui"}', encoding="utf-8")
            (root / "README.md").write_text("# Existing guide\n\nManual setup information.\n", encoding="utf-8")
            (root / "HACKATHON_PROBLEM_STATEMENT.md").write_text(
                "A fintech payment service processes secure transaction workflows.", encoding="utf-8"
            )
            generator.update_readme(root)
            first = (root / "README.md").read_text(encoding="utf-8")
            generator.update_readme(root)
            second = (root / "README.md").read_text(encoding="utf-8")
            self.assertEqual(first, second)
            self.assertIn("# Existing guide\n\nManual setup information.", second)
            self.assertIn("Fintech", second)
            self.assertIn("Transaction safety", second)
            self.assertEqual(second.count(generator.START), 1)

    def test_does_not_read_environment_secret_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".env").write_text("TOKEN=very-secret", encoding="utf-8")
            info = generator.infer(root)
            self.assertNotIn("very-secret", info["corpus"])

    def test_adds_detected_python_setup_and_test_commands(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
            (root / "run.py").write_text("print('run')\n", encoding="utf-8")
            (root / "tests").mkdir()
            rendered = generator.render(generator.infer(root, statement_path=None))
            self.assertIn("python -m pip install -r requirements.txt", rendered)
            self.assertIn("python run.py", rendered)
            self.assertIn("python -m unittest discover -s tests -v", rendered)

    def test_ignores_bundled_cli_examples_when_inferencing_project_category(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            package_docs = root / "tools" / "whackiest-cli"
            package_docs.mkdir(parents=True)
            (package_docs / "README.md").write_text("Fintech payment transaction tooling", encoding="utf-8")
            (root / "README.md").write_text("A web application for personal follow-through", encoding="utf-8")
            (root / "HACKATHON_PROBLEM_STATEMENT.md").write_text(
                "LifeAnchor is a personal accountability web application.", encoding="utf-8"
            )
            info = generator.infer(root)
            self.assertEqual("Web application", info["category"])


class InstallerTests(unittest.TestCase):
    def test_init_installs_hooks_and_templates_without_overwriting_workflow(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            hooks = root / ".git" / "hooks"
            hooks.mkdir(exist_ok=True)
            old_hook = hooks / "prepare-commit-msg"
            old_hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            workflow = root / ".github" / "workflows" / "whackiest-readme.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("# keep this workflow\n", encoding="utf-8")
            old_cwd = Path.cwd()
            try:
                os.chdir(root)
                init_repo()
            finally:
                os.chdir(old_cwd)
            self.assertIn("exit 0", (hooks / "prepare-commit-msg.whackiest-backup").read_text())
            self.assertIn("whackiest.cli", old_hook.read_text())
            self.assertTrue((hooks / "commit-msg").exists())
            self.assertEqual("# keep this workflow\n", workflow.read_text())
            self.assertTrue((root / ".github" / "scripts" / "whackiest-readme.py").exists())

    def test_hooks_suggest_and_reject_invalid_prefix(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
            subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)
            (root / "src").mkdir()
            (root / "src" / "login.py").write_text("def add_google_login():\n    return True\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "src/login.py"], check=True)
            message = root / ".git" / "COMMIT_EDITMSG"
            hook_env = dict(os.environ, PYTHONPATH=str(ROOT))
            # Exercise the installed shell hook so both suggestion and validation paths run.
            old_cwd = Path.cwd()
            try:
                os.chdir(root)
                init_repo()
                hooks = root / ".git" / "hooks"
                subprocess.run([str(hooks / "prepare-commit-msg"), str(message)], env=hook_env, check=True)
                self.assertTrue(message.read_text(encoding="utf-8").startswith("whack:"))
                message.write_text("feat: add login\n", encoding="utf-8")
                rejected = subprocess.run(
                    [str(hooks / "commit-msg"), str(message)], env=hook_env,
                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                self.assertNotEqual(0, rejected.returncode)
                message.write_text("whack: add google login\n", encoding="utf-8")
                subprocess.run([str(hooks / "commit-msg"), str(message)], env=hook_env, check=True)
            finally:
                os.chdir(old_cwd)


if __name__ == "__main__":
    unittest.main()
