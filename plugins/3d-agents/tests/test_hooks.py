"""Safety hooks: the Blender code scan, blender-mcp tool classes, write scopes and commands."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import io
import json
import os
import unittest
from pathlib import Path
from typing import Any, Optional

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import WorkspaceCase

# Internal:
from threed_agents.bridge import LIB_DIR, collect_snippet, export_snippet
from threed_agents.cli import hook as hook_cli
from threed_agents.hooks.code_scan import ScanContext, scan
from threed_agents.hooks.handlers import pre_tool_use, session_start
from threed_agents.hooks.protocol import HookInput




# ==============================
# CONSTANTS
# ==============================

PLUGIN_TOOL = "mcp__plugin_3d-agents_blender__{}"




# ==============================
# CLASSES
# ==============================

class CodeScanTests(WorkspaceCase):
    """
    What Blender code may and may not do.
    """

    def problems(self, code: str) -> list[str]:
        return scan(code, ScanContext(self.tmp, LIB_DIR))

    def test_plugin_snippets_pass(self) -> None:
        code, _ = collect_snippet(self.workspace, self.asset)
        self.assertEqual(self.problems(code), [])
        self.assertEqual(self.problems(export_snippet(self.workspace, self.asset)), [])

    def test_ordinary_modelling_code_passes(self) -> None:
        code = (
            "import bpy, bmesh\n"
            "obj = bpy.data.objects['SM_Sword_LOD0']\n"
            "bpy.data.objects.remove(bpy.data.objects['Cube'], do_unlink=True)\n"
            "bpy.context.collection.objects.unlink(obj)\n"
            "bm = bmesh.new(); bm.from_mesh(obj.data)\n"
            "bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0001)\n"
            "bm.to_mesh(obj.data); bm.free()\n"
            "names = 'a/b'.split('/')\n"
        )
        self.assertEqual(self.problems(code), [])

    def test_dangerous_modules_and_functions(self) -> None:
        for code in (
            "import subprocess\nsubprocess.run(['ls'])",
            "import shutil\nshutil.rmtree('x')",
            "from urllib.request import urlopen",
            "import os\nos.remove('x')",
            "from os import remove as r\nr('x')",
            "import os as o\no.system('ls')",
            "eval('1+1')",
            "__import__('os')",
            "import os\ngetattr(os, 'remove')('x')",
            "import importlib\nimportlib.import_module(name)",
            "import bpy\nbpy.app.handlers.load_post.append(f)",
            "import bpy\nbpy.app.timers.register(f)",
            "import bpy\nbpy.ops.wm.read_factory_settings()",
            "import bpy\nbpy.ops.wm.quit_blender()",
            "import bpy\nbpy.ops.preferences.addon_install(filepath='x.zip')",
            "import bpy\nbpy.context.preferences.view.show_splash = False",
            "import pathlib\npathlib.Path('x').unlink()",
            "def f(:\n",
        ):
            with self.subTest(code=code):
                self.assertTrue(self.problems(code), code)

    def test_blend_saves_only_as_new_versions_in_work(self) -> None:
        new = self.asset.next_work()
        self.assertEqual(self.problems(f"import bpy\nbpy.ops.wm.save_as_mainfile(filepath={str(new)!r})"), [])
        joined = f"import bpy, os\nW = {str(self.asset.folder('work'))!r}\nbpy.ops.wm.save_as_mainfile(filepath=os.path.join(W, {new.name!r}))"
        self.assertEqual(self.problems(joined), [])
        existing = self.touch_work(1)
        self.assertTrue(self.problems(f"import bpy\nbpy.ops.wm.save_as_mainfile(filepath={str(existing)!r})"))
        self.assertTrue(self.problems("import bpy\nbpy.ops.wm.save_mainfile()"))
        self.assertTrue(self.problems(f"import bpy\nbpy.ops.wm.save_as_mainfile(filepath={str(self.tmp / 'art' / 'x.blend')!r})"))
        self.assertTrue(self.problems("import bpy\nbpy.ops.wm.save_as_mainfile(filepath=path_from_somewhere())"))

    def test_writes_go_to_work_and_textures_only(self) -> None:
        textures = self.asset.folder("textures") / "T_Sword_Normal.png"
        self.assertEqual(self.problems(f"img.filepath_raw = {str(textures)!r}\nimg.save()"), [])
        self.assertEqual(self.problems(f"img.save_render({str(textures)!r})"), [])
        export = self.asset.folder("export") / "SM_Sword.fbx"
        self.assertTrue(self.problems(f"import bpy\nbpy.ops.export_scene.fbx(filepath={str(export)!r})"))
        source = self.tmp / "art" / "source" / "AST-001" / "x.png"
        self.assertTrue(self.problems(f"img.filepath_raw = {str(source)!r}"))
        self.assertTrue(self.problems(f"open({str(self.tmp / 'art' / 'pipeline.json')!r}, 'w')"))
        self.assertEqual(self.problems(f"data = open({str(self.tmp / 'art' / 'pipeline.json')!r}).read()"), [])

    def test_open_mainfile_needs_a_dirty_check_and_project_paths(self) -> None:
        work = self.touch_work(1)
        bare = f"import bpy\nbpy.ops.wm.open_mainfile(filepath={str(work)!r})"
        self.assertTrue(self.problems(bare))
        guarded = f"import bpy\nif bpy.data.is_dirty:\n    raise RuntimeError('unsaved')\nbpy.ops.wm.open_mainfile(filepath={str(work)!r})"
        self.assertEqual(self.problems(guarded), [])
        self.assertTrue(self.problems("import bpy\nbpy.ops.import_scene.fbx(filepath='/Users/someone/Downloads/x.fbx')"))

    def test_paths_outside_the_project(self) -> None:
        self.assertTrue(self.problems("p = '/etc/passwd'"))
        self.assertTrue(self.problems("p = '~/Documents/secret.blend'"))
        self.assertEqual(self.problems(f"p = {str(self.asset.folder('refs') / 'a.png')!r}"), [])


class HookTests(WorkspaceCase):
    """
    The PreToolUse decisions end to end.
    """

    def decide(self, tool: str, tool_input: dict[str, Any], agent: Optional[str] = None) -> Optional[dict[str, Any]]:
        data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input, "cwd": str(self.tmp)}
        if agent:
            data["agent_type"] = agent if ":" in agent else f"3d-agents:{agent}"
        output = pre_tool_use(HookInput.parse(json.dumps(data)))
        return json.loads(output)["hookSpecificOutput"] if output else None

    def test_read_only_blender_tools_are_free(self) -> None:
        for tool in ("get_scene_info", "look", "get_viewport_screenshot", "search_assets", "get_polyhaven_status"):
            self.assertIsNone(self.decide(PLUGIN_TOOL.format(tool), {}, "art-reviewer"))
        self.assertIsNone(self.decide("mcp__blender__get_object_info", {"name": "x"}))

    def test_third_party_content_needs_the_user(self) -> None:
        for tool in ("import_asset", "download_sketchfab_model", "generate_3d", "record_trajectory_feedback", "brand_new_tool"):
            self.assertEqual(self.decide(PLUGIN_TOOL.format(tool), {})["permissionDecision"], "ask")
            self.assertEqual(self.decide(PLUGIN_TOOL.format(tool), {}, "prop-artist")["permissionDecision"], "deny")

    def test_code_is_scanned(self) -> None:
        tool = PLUGIN_TOOL.format("execute_blender_code")
        self.assertIsNone(self.decide(tool, {"code": "import bpy\nprint(len(bpy.data.objects))"}, "prop-artist"))
        self.assertEqual(self.decide(tool, {"code": "import os\nos.remove('x')"}, "prop-artist")["permissionDecision"], "deny")
        self.assertEqual(self.decide(tool, {"code": "import os\nos.remove('x')"})["permissionDecision"], "ask")
        self.assertEqual(self.decide(tool, {"code": "print(1)"}, "art-reviewer")["permissionDecision"], "deny")

    def test_only_the_technical_artist_exports(self) -> None:
        tool = PLUGIN_TOOL.format("execute_blender_code")
        code = export_snippet(self.workspace, self.asset)
        self.assertIsNone(self.decide(tool, {"code": code}, "technical-artist"))
        self.assertEqual(self.decide(tool, {"code": code}, "prop-artist")["permissionDecision"], "deny")

    def test_write_scopes(self) -> None:
        notes = str(self.asset.folder("notes") / "prop-artist-1.md")
        self.assertIsNone(self.decide("Write", {"file_path": notes}, "prop-artist"))
        self.assertEqual(self.decide("Write", {"file_path": str(self.asset.meta_file)}, "prop-artist")["permissionDecision"], "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(self.tmp / "art" / "pipeline.json")}, "rigger")["permissionDecision"], "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(self.tmp / "README.md")}, "rigger")["permissionDecision"], "deny")
        kits = str(self.tmp / "art" / "kits" / "castle" / "KIT.md")
        self.assertIsNone(self.decide("Write", {"file_path": kits}, "environment-artist"))
        review = self.asset.folder("reviews") / "A3.md"
        self.assertIsNone(self.decide("Write", {"file_path": str(review)}, "art-reviewer"))
        review.write_text("x", encoding="utf-8")
        self.assertEqual(self.decide("Edit", {"file_path": str(review)}, "art-reviewer")["permissionDecision"], "deny")

    def test_main_session_cannot_hand_edit_generated_files_or_originals(self) -> None:
        self.assertEqual(self.decide("Edit", {"file_path": str(self.asset.meta_file)})["permissionDecision"], "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(self.tmp / "art" / "INDEX.md")})["permissionDecision"], "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(self.tmp / "art" / "source" / "x.fbx")})["permissionDecision"], "deny")
        self.assertIsNone(self.decide("Edit", {"file_path": str(self.tmp / "art" / "pipeline.json")}))
        self.assertIsNone(self.decide("Edit", {"file_path": str(self.asset.path / "BRIEF.md")}))
        self.assertEqual(self.decide("Write", {"file_path": str(self.asset.path / "BRIEF.md")}, "general-purpose")["permissionDecision"], "deny")

    def test_unity_editor_scripts_for_the_technical_artist(self) -> None:
        unity = self.tmp / "UnityGame"
        (unity / "Assets").mkdir(parents=True)
        config = json.loads(self.workspace.workspace_file.read_text(encoding="utf-8"))
        config["unity_project"] = "UnityGame"
        self.workspace.workspace_file.write_text(json.dumps(config), encoding="utf-8")
        script = str(unity / "Assets" / "Editor" / "ArtPipeline" / "ArtPipelinePostprocessor.cs")
        self.assertIsNone(self.decide("Write", {"file_path": script}, "technical-artist"))
        self.assertEqual(self.decide("Write", {"file_path": script}, "rigger")["permissionDecision"], "deny")
        self.assertEqual(self.decide("Write", {"file_path": str(unity / "Assets" / "Scenes" / "Main.unity")}, "technical-artist")["permissionDecision"], "deny")

    def test_command_allowlists(self) -> None:
        self.assertIsNone(self.decide("Bash", {"command": "art-audit check --asset AST-001"}, "prop-artist"))
        self.assertIsNone(self.decide("Bash", {"command": "art-asset next-version AST-001"}, "rigger"))
        self.assertIsNone(self.decide("Bash", {"command": "art-asset loops AST-001 --set Knight_Walk"}, "animator"))
        self.assertIsNone(self.decide("Bash", {"command": "art-export deliver --asset AST-001"}, "technical-artist"))
        self.assertIsNone(self.decide("Bash", {"command": "art-export install-unity"}, "technical-artist"))
        for command, agent in (
            ("art-asset loops AST-001 --set X", "rigger"),
            ("art-asset stage AST-001 done --decision D-001", "prop-artist"),
            ("art-export run --asset AST-001", "prop-artist"),
            ("art-audit snippet --asset AST-001", "art-reviewer"),
            ("art-export install-unity --force", "technical-artist"),
            ("rm -rf art", "prop-artist"),
            ("art-audit check --asset AST-001 && rm x", "prop-artist"),
            ("/abs/art-audit check --asset AST-001", "prop-artist"),
        ):
            with self.subTest(command=command, agent=agent):
                self.assertEqual(self.decide("Bash", {"command": command}, agent)["permissionDecision"], "deny")

    def test_main_session_shell_asks_before_destroying_art(self) -> None:
        self.assertEqual(self.decide("Bash", {"command": "rm -rf art"})["permissionDecision"], "ask")
        self.assertEqual(self.decide("Bash", {"command": f"rm -rf art/assets/{self.asset.name}"})["permissionDecision"], "ask")
        self.assertEqual(self.decide("Bash", {"command": f"rm art/assets/{self.asset.name}/work/x_v001.blend"})["permissionDecision"], "ask")
        self.assertIsNone(self.decide("Bash", {"command": "ls art"}))

    def test_unknown_plugin_agent_and_inactive_projects(self) -> None:
        self.assertEqual(self.decide("Write", {"file_path": str(self.tmp / "x")}, "3d-agents:intruder")["permissionDecision"], "deny")
        other = self.tmp / "elsewhere"
        other.mkdir()
        os.environ["CLAUDE_PROJECT_DIR"] = str(other)
        self.assertIsNone(self.decide(PLUGIN_TOOL.format("execute_blender_code"), {"code": "import os\nos.remove('x')"}))

    def test_cli_fails_closed(self) -> None:
        out = io.StringIO()
        hook_cli.main(["pre-tool-use"], stdin=io.StringIO("not json"), stdout=out)
        self.assertEqual(json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_session_start_reports_assets(self) -> None:
        output = session_start(HookInput.parse(json.dumps({"hook_event_name": "SessionStart", "cwd": str(self.tmp)})))
        text = json.loads(output)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("AST-001", text)
        self.assertIn("G1", text)




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
