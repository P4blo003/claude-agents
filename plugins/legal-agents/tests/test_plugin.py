"""Matter management, and consistency between the plugin's files (agents, policy, templates, hooks)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
import os
import re
import unittest
from pathlib import Path

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import CLOCK, PLUGIN_ROOT, WorkspaceCase

# Internal:
from legal_agents import TOOL_VERSION
from legal_agents.deadlines.regime import PARAM_CHECKS
from legal_agents.hooks.policy import AGENT_POLICIES
from legal_agents.matter.inventory import take_inventory
from legal_agents.matter.setup import TEMPLATES, init_workspace, new_matter, slugify
from legal_agents.workspace import DEFAULT_ALLOWED_HOSTS, Workspace




# ==============================
# CONSTANTS
# ==============================

AGENTS_DIR = PLUGIN_ROOT / "agents"
VALID_TOOLS = {"Read", "Grep", "Glob", "Write", "Edit", "Bash", "WebSearch", "WebFetch"}




# ==============================
# CLASSES
# ==============================

class MatterTests(WorkspaceCase):
    """
    Workspace setup, matter creation and the document inventory.
    """

    def test_init_is_idempotent_and_protects_documents_from_git(self) -> None:
        project = self.tmp / "nuevo"
        project.mkdir()
        _, created = init_workspace(project)
        self.assertIn("legal/workspace.json", created)
        self.assertEqual(init_workspace(project)[1], [])
        self.assertIn("*", (project / "legal" / ".gitignore").read_text(encoding="utf-8").splitlines())

    def test_new_matters_are_numbered_and_laid_out(self) -> None:
        workspace = Workspace(self.tmp)
        first = new_matter(workspace, "Fianza del alquiler", today=CLOCK.now().date())
        second = new_matter(workspace, "Fianza del alquiler", today=CLOCK.now().date())
        self.assertEqual(first.slug, "2026-002-fianza-del-alquiler")  # 2026-001 exists already.
        self.assertEqual(second.slug, "2026-003-fianza-del-alquiler")
        for name in ("MATTER.md", "matter.json", "DECISIONS.md", "facts/FACTS.md", "authorities/notes", "deadlines/requests"):
            self.assertTrue((first.path / name).exists(), name)
        self.assertEqual(first.settings().title, "Fianza del alquiler")
        self.assertIn(first.slug, (self.tmp / "legal" / "INDEX.md").read_text(encoding="utf-8"))
        self.assertEqual(slugify("Recurso ¡multa! de TRÁFICO"), "recurso-multa-de-trafico")

    def test_inventory_detects_modified_and_missing_originals(self) -> None:
        document = self.matter.documents_dir / "carta.txt"
        document.write_text("v1", encoding="utf-8")
        (self.matter.documents_dir / ".DS_Store").write_text("x", encoding="utf-8")
        first = take_inventory(self.matter, CLOCK)
        self.assertEqual((first.new, first.total), (["DOC-001"], 1))
        document.write_text("v2", encoding="utf-8")
        self.assertEqual(take_inventory(self.matter, CLOCK).modified, ["DOC-001"])
        document.unlink()
        self.assertEqual(take_inventory(self.matter, CLOCK).missing, ["DOC-001"])
        self.assertIn("AUSENTE", self.matter.evidence_md.read_text(encoding="utf-8"))


class ConsistencyTests(unittest.TestCase):
    """
    The plugin's files agree with each other.
    """

    def test_every_agent_has_a_policy_and_valid_frontmatter(self) -> None:
        names = set()
        for path in sorted(AGENTS_DIR.glob("*.md")):
            fields = frontmatter(path)
            self.assertEqual(fields["name"], path.stem)
            self.assertIn(fields["model"], {"sonnet", "opus", "haiku", "inherit"})
            tools = {t.strip() for t in fields["tools"].split(",")}
            self.assertLessEqual(tools, VALID_TOOLS, path.name)
            self.assertTrue(fields["description"])
            names.add(fields["name"])
            policy = AGENT_POLICIES[fields["name"]]
            self.assertEqual("Bash" in tools, bool(policy.commands), f"{path.name}: Bash tool and command policy disagree")
        self.assertEqual(names, set(AGENT_POLICIES))

    def test_skills_frontmatter(self) -> None:
        for name in ("lead-counsel", "law-watch"):
            fields = frontmatter(PLUGIN_ROOT / "skills" / name / "SKILL.md")
            self.assertEqual(fields["name"], name)
            self.assertEqual(fields["disable-model-invocation"], "true")

    def test_workspace_template_lists_the_default_hosts(self) -> None:
        data = json.loads((TEMPLATES / "workspace.json").read_text(encoding="utf-8"))
        self.assertEqual(tuple(data["allowed_hosts"]), DEFAULT_ALLOWED_HOSTS)

    def test_regime_templates_carry_no_values_and_only_known_parameters(self) -> None:
        for path in sorted((TEMPLATES / "regimes").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if "params" not in data:
                continue
            self.assertEqual(data["id"], path.stem)
            for name, param in data["params"].items():
                self.assertIn(name, PARAM_CHECKS, f"{path.name}: {name}")
                self.assertIsNone(param["value"], f"{path.name}: {name} must not carry a legal value")
            self.assertTrue(data["provisions_to_verify"])

    def test_hooks_json_points_to_an_executable_dispatcher(self) -> None:
        data = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data["hooks"]), {"PreToolUse", "PostToolUse", "SessionStart"})
        for name in ("legal-hook", "legal-sources", "legal-deadline", "legal-matter"):
            self.assertTrue(os.access(PLUGIN_ROOT / "bin" / name, os.X_OK), name)
        for entries in data["hooks"].values():
            for entry in entries:
                for hook in entry["hooks"]:
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/bin/legal-hook", hook["command"])
                    self.assertLessEqual(hook["timeout"], 15)

    def test_plugin_manifest(self) -> None:
        data = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "legal-agents")
        self.assertEqual(data["version"], TOOL_VERSION)




# ==============================
# FUNCTIONS
# ==============================

def frontmatter(path: Path) -> dict[str, str]:
    """
    Parse the YAML frontmatter of an agent or skill file (flat ``key: value`` lines only).

    Args:
        path (Path): The Markdown file.

    Returns:
        dict[str, str]: The fields.
    """
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} has no frontmatter"
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
