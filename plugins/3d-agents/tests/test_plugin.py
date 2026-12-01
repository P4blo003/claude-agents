"""Consistency between the plugin's files: agents, policies, commands, hooks, skills, templates and manifests."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import json
import os
import re
import subprocess
import unittest
from pathlib import Path

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import PLUGIN_ROOT

# Internal:
from threed_agents import PLUGIN_NAME, TOOL_VERSION
from threed_agents.export_settings import FBX_SETTINGS
from threed_agents.hooks.policy import AGENT_POLICIES, BLENDER_FULL, BLENDER_READ




# ==============================
# CONSTANTS
# ==============================

AGENTS_DIR = PLUGIN_ROOT / "agents"
BLENDER_TOOLS = f"mcp__plugin_{PLUGIN_NAME}_blender__*"
VALID_TOOLS = {"Read", "Grep", "Glob", "Write", "Edit", "Bash", BLENDER_TOOLS}
MODELS = {"opus", "sonnet"}
COMMAND_MENTION = re.compile(r"`(art-(?:asset|audit|export)) ([a-z][a-z-]*)")




# ==============================
# FUNCTIONS
# ==============================

def frontmatter(path: Path) -> tuple[dict[str, str], str]:
    """
    Split a Markdown file into its YAML front matter (flat ``key: value``) and body.

    Args:
        path (Path): The file.

    Returns:
        tuple[dict[str, str], str]: The fields and the body.
    """
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if not match:
        raise AssertionError(f"{path.name}: no front matter")
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip().strip('"')
    return fields, match.group(2)




# ==============================
# CLASSES
# ==============================

class AgentTests(unittest.TestCase):
    """
    Agent definitions against the hook policy.
    """

    def agents(self) -> dict[str, tuple[dict[str, str], str]]:
        return {p.stem: frontmatter(p) for p in sorted(AGENTS_DIR.glob("*.md"))}

    def test_every_agent_has_a_policy_and_vice_versa(self) -> None:
        self.assertEqual(set(self.agents()), set(AGENT_POLICIES))

    def test_front_matter(self) -> None:
        for name, (fields, body) in self.agents().items():
            with self.subTest(agent=name):
                self.assertEqual(fields["name"], name)
                self.assertIn(fields["model"], MODELS)
                self.assertGreater(len(fields["description"]), 80)
                tools = {t.strip() for t in fields["tools"].split(",")}
                self.assertLessEqual(tools, VALID_TOOLS)
                self.assertIn(BLENDER_TOOLS, tools)
                self.assertIn("Report back to the coordinator", body)

    def test_tools_match_the_policy(self) -> None:
        for name, (fields, _) in self.agents().items():
            policy = AGENT_POLICIES[name]
            tools = {t.strip() for t in fields["tools"].split(",")}
            with self.subTest(agent=name):
                self.assertEqual("Bash" in tools, bool(policy.commands))
                if not policy.write_dirs:
                    self.assertNotIn("Edit", tools)  # Create-only agents (the reviewer) never edit.
                self.assertIn(policy.blender, (BLENDER_FULL, BLENDER_READ))

    def test_commands_named_in_prompts_are_allowed(self) -> None:
        for name, (_, body) in self.agents().items():
            policy = AGENT_POLICIES[name]
            for program, subcommand in COMMAND_MENTION.findall(body):
                with self.subTest(agent=name, command=f"{program} {subcommand}"):
                    self.assertIn(program, policy.commands)
                    self.assertTrue(policy.commands[program].allows(subcommand))

    def test_only_the_reviewer_is_read_only_in_blender(self) -> None:
        read_only = {n for n, p in AGENT_POLICIES.items() if p.blender == BLENDER_READ}
        self.assertEqual(read_only, {"art-reviewer"})


class PackagingTests(unittest.TestCase):
    """
    Manifests, hooks, binaries, skills and templates.
    """

    def test_plugin_and_marketplace(self) -> None:
        plugin = json.loads((PLUGIN_ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual((plugin["name"], plugin["version"]), (PLUGIN_NAME, TOOL_VERSION))
        marketplace = json.loads((PLUGIN_ROOT.parents[1] / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = next(p for p in marketplace["plugins"] if p["name"] == PLUGIN_NAME)
        self.assertEqual((PLUGIN_ROOT.parents[1] / entry["source"]).resolve(), PLUGIN_ROOT)

    def test_mcp_server_is_blender(self) -> None:
        servers = json.loads((PLUGIN_ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(list(servers), ["blender"])
        self.assertEqual(servers["blender"]["command"], "uvx")

    def test_hooks_point_to_the_dispatcher(self) -> None:
        hooks = json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(set(hooks), {"PreToolUse", "SessionStart"})
        matcher = re.compile(hooks["PreToolUse"][0]["matcher"])
        for tool in ("Write", "Edit", "Bash", f"mcp__plugin_{PLUGIN_NAME}_blender__execute_blender_code", "mcp__blender__import_asset"):
            self.assertTrue(matcher.match(tool), tool)
        for event in hooks.values():
            for group in event:
                for hook in group["hooks"]:
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}/bin/art-hook", hook["command"])

    def test_binaries_run(self) -> None:
        for name in ("art-asset", "art-audit", "art-export", "art-hook"):
            path = PLUGIN_ROOT / "bin" / name
            self.assertTrue(os.access(path, os.X_OK), name)
        for name in ("art-asset", "art-audit", "art-export"):
            result = subprocess.run([str(PLUGIN_ROOT / "bin" / name), "--version"], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(TOOL_VERSION, result.stdout)

    def test_skills(self) -> None:
        for name in ("art-director", "asset-audit"):
            fields, body = frontmatter(PLUGIN_ROOT / "skills" / name / "SKILL.md")
            self.assertEqual(fields["name"], name)
            self.assertEqual(fields["disable-model-invocation"], "true")
        _, director = frontmatter(PLUGIN_ROOT / "skills" / "art-director" / "SKILL.md")
        for agent in AGENT_POLICIES:
            self.assertIn(f"3d-agents:{agent}", director)

    def test_templates(self) -> None:
        templates = PLUGIN_ROOT / "skills" / "art-director" / "templates"
        for name in ("ART-BIBLE.md", "DECISIONS.md", "BRIEF.md"):
            self.assertTrue((templates / name).is_file(), name)
        placeholders = set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", (templates / "BRIEF.md").read_text(encoding="utf-8")))
        self.assertEqual(placeholders, {"ID", "NAME", "CLASS", "ORIGIN", "TRIS_MAX", "LODS", "LOD_RATIOS", "MATERIALS_MAX", "TEXTURE_MAX", "TEXEL", "UV2", "SKINNED"})

    def test_export_settings_for_unity(self) -> None:
        self.assertEqual((FBX_SETTINGS["axis_forward"], FBX_SETTINGS["axis_up"]), ("-Z", "Y"))
        self.assertEqual(FBX_SETTINGS["apply_scale_options"], "FBX_SCALE_ALL")
        self.assertTrue(FBX_SETTINGS["use_armature_deform_only"])
        self.assertFalse(FBX_SETTINGS["add_leaf_bones"])
        self.assertFalse(FBX_SETTINGS["embed_textures"])

    def test_unity_importer_is_shipped(self) -> None:
        source = (PLUGIN_ROOT / "unity" / "Editor" / "ArtPipeline" / "ArtPipelinePostprocessor.cs").read_text(encoding="utf-8")
        self.assertEqual(source.count("{"), source.count("}"))
        for name in ("bakeAxisConversion", "OnPreprocessMaterialDescription", "_Collider", ".art.json", "Universal Render Pipeline/Lit"):
            self.assertIn(name, source)




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
