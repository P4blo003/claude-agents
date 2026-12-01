"""Workspace setup, assets, imported originals, the pipeline presets and the CLIs."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import contextlib
import io
import json
import os
import stat
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import WorkspaceCase, clean_weapon_stats

# Internal:
from threed_agents.assets import registry
from threed_agents.cli import asset as asset_cli
from threed_agents.cli import audit as audit_cli
from threed_agents.cli import export as export_cli
from threed_agents.errors import PipelineError, WorkspaceError
from threed_agents.pipeline.model import Pipeline, validate
from threed_agents.pipeline.presets import ASSET_CLASSES, PRESETS, build_pipeline
from threed_agents.workspace import Workspace




# ==============================
# CLASSES
# ==============================

class PipelineTests(unittest.TestCase):
    """
    Presets and validation.
    """

    def test_every_preset_is_valid_and_complete(self) -> None:
        for preset in PRESETS:
            pipeline = Pipeline(build_pipeline(preset))
            self.assertEqual(set(pipeline.classes), set(ASSET_CLASSES))
            self.assertFalse(pipeline.approved)

    def test_budgets_grow_from_mobile_to_realistic(self) -> None:
        mobile, stylized, realistic = (build_pipeline(p)["classes"] for p in ("mobile", "stylized-pc", "realistic-pc-console"))
        for name in ASSET_CLASSES:
            self.assertLess(mobile[name]["tris_max"], stylized[name]["tris_max"], name)
            self.assertLess(stylized[name]["tris_max"], realistic[name]["tris_max"], name)

    def test_validation_catches_bad_values(self) -> None:
        data = build_pipeline("stylized-pc")
        data["classes"]["weapon"]["texture_max"] = 1000
        data["classes"]["weapon"]["lod_ratios"] = [0.25, 0.5]
        data["naming"]["mesh"] = "("
        data["skinning"]["max_influences"] = 0
        problems = " ".join(validate(data))
        for fragment in ("power of two", "lod_ratios", "naming.mesh", "max_influences"):
            self.assertIn(fragment, problems)
        with self.assertRaises(PipelineError):
            Pipeline(data)

    def test_unknown_preset_and_class(self) -> None:
        with self.assertRaises(KeyError):
            build_pipeline("ps1")
        with self.assertRaises(PipelineError):
            Pipeline(build_pipeline("mobile")).asset_class("spaceship")


class AssetTests(WorkspaceCase):
    """
    Assets, originals and the index.
    """

    def test_init_is_idempotent_and_keeps_edits(self) -> None:
        self.workspace.pipeline_file.write_text(self.workspace.pipeline_file.read_text(encoding="utf-8").replace('"approved": false', '"approved": true'), encoding="utf-8")
        _, created = registry.init_workspace(self.tmp, "mobile")
        self.assertEqual(created, [])
        self.assertTrue(Pipeline.load(self.workspace.pipeline_file).approved)
        self.assertEqual(Pipeline.load(self.workspace.pipeline_file).data["preset"], "stylized-pc")

    def test_new_assets_are_numbered_and_laid_out(self) -> None:
        second = registry.new_asset(self.workspace, "Muro de castillo (2 m)", "architecture_module")
        self.assertEqual((second.id, second.slug), ("AST-002", "muro-de-castillo-2-m"))
        for folder in ("refs", "work", "textures", "export", "reports", "reviews", "notes"):
            self.assertTrue(second.folder(folder).is_dir(), folder)
        brief = (second.path / "BRIEF.md").read_text(encoding="utf-8")
        self.assertIn("4000", brief)
        self.assertNotIn("{{", brief)
        self.assertEqual(second.meta()["stage"], "brief")
        self.assertEqual(self.workspace.asset("AST-002").path, second.path)
        self.assertEqual(self.workspace.asset(second.name).id, "AST-002")
        with self.assertRaises(WorkspaceError):
            self.workspace.asset("../AST-002")

    def test_work_versions(self) -> None:
        self.assertEqual(self.asset.next_work().name, "espada-larga_v001.blend")
        self.touch_work(1)
        self.touch_work(7)
        self.assertEqual(self.asset.latest_work().name, "espada-larga_v007.blend")
        self.assertEqual(self.asset.next_work().name, "espada-larga_v008.blend")

    def test_reports_of_the_same_second_keep_their_order(self) -> None:
        reports = self.asset.folder("reports")
        for name in ("audit-20261201T100000Z.json", "audit-20261201T100000Z-2.json", "audit-20261201T095959Z.json", "audit-notes.json"):
            (reports / name).write_text("{}", encoding="utf-8")
        self.assertEqual([p.name for p in self.asset.reports("audit")],
                         ["audit-20261201T095959Z.json", "audit-20261201T100000Z.json", "audit-20261201T100000Z-2.json"])

    def test_import_protects_and_verifies_originals(self) -> None:
        outside = self.tmp / "downloads"
        outside.mkdir()
        (outside / "knight.gltf").write_text("{}", encoding="utf-8")
        (outside / "knight.bin").write_bytes(b"\x00\x01")
        (outside / "textures").mkdir()
        (outside / "textures" / "albedo.png").write_bytes(b"png")
        asset, files = registry.import_original(self.workspace, outside, "Caballero", "character_hero")
        self.assertEqual({f["path"] for f in files}, {"AST-002/knight.gltf", "AST-002/knight.bin", "AST-002/textures/albedo.png"})
        copied = self.workspace.source_dir / "AST-002" / "knight.bin"
        self.assertFalse(os.stat(copied).st_mode & stat.S_IWUSR)
        self.assertEqual(asset.meta()["origin"], "imported")
        self.assertEqual({c.state for c in registry.verify_sources(self.workspace)}, {"ok"})
        os.chmod(copied, 0o644)
        copied.write_bytes(b"changed")
        (self.workspace.source_dir / "AST-002" / "knight.gltf").unlink()
        states = {c.path: c.state for c in registry.verify_sources(self.workspace)}
        self.assertEqual((states["AST-002/knight.bin"], states["AST-002/knight.gltf"]), ("modified", "missing"))

    def test_import_rejects_non_models_and_workspace_files(self) -> None:
        text = self.tmp / "notes.txt"
        text.write_text("x", encoding="utf-8")
        with self.assertRaises(WorkspaceError):
            registry.import_original(self.workspace, text, "x", "weapon")
        with self.assertRaises(WorkspaceError):
            registry.import_original(self.workspace, self.workspace.pipeline_file, "x", "weapon")

    def test_stage_license_and_loops(self) -> None:
        with self.assertRaises(WorkspaceError):
            registry.set_stage(self.workspace, self.asset, "mesh", "approved")
        meta = registry.set_stage(self.workspace, self.asset, "mesh", "D-003")
        self.assertEqual((meta["stage"], meta["history"][-1]["decision"]), ("mesh", "D-003"))
        registry.add_license(self.asset, "polyhaven", "rock_wall_08", "CC0", "https://polyhaven.com/a/rock_wall_08")
        self.assertEqual(self.asset.meta()["licenses"][0]["license"], "CC0")
        with self.assertRaises(WorkspaceError):
            registry.add_license(self.asset, "polyhaven", "x", " ")
        self.assertEqual(registry.set_loops(self.asset, ["Knight_Walk", " ", "Knight_Idle"])["loops"], ["Knight_Idle", "Knight_Walk"])


class CliTests(WorkspaceCase):
    """
    The command-line tools (without Blender).
    """

    def call(self, main: object, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))  # type: ignore[operator]
        return code, out.getvalue() + err.getvalue()

    def test_asset_commands(self) -> None:
        code, text = self.call(asset_cli.main, "new", "Escudo", "--class", "weapon")
        self.assertEqual(code, 0, text)
        code, text = self.call(asset_cli.main, "status", "--json")
        self.assertEqual([row["id"] for row in json.loads(text)], ["AST-001", "AST-002"])
        code, text = self.call(asset_cli.main, "new", "X", "--class", "spaceship")
        self.assertEqual(code, 3)
        self.assertIn("spaceship", text)
        code, text = self.call(asset_cli.main, "show", "AST-001")
        self.assertEqual(json.loads(text)["budget"]["tris_max"], 3000)

    def test_audit_check_and_exit_codes(self) -> None:
        work = self.touch_work(1)
        self.set_meta(stage="export")
        self.write_stats(clean_weapon_stats(work_file=str(work)))
        code, text = self.call(audit_cli.main, "check", "--asset", "AST-001")
        self.assertEqual(code, 0, text)
        self.assertIn("APROBADA", text)
        bad = clean_weapon_stats(work_file=str(work))
        bad["objects"][0]["mesh"]["ngons"] = 4
        self.write_stats(bad, "stats-20261201T110000Z.json")
        code, text = self.call(audit_cli.main, "check", "--asset", "AST-001")
        self.assertEqual(code, 1)
        self.assertIn("mesh.ngons", text)
        code, text = self.call(audit_cli.main, "show", "--asset", "AST-001")
        self.assertEqual(code, 1)

    def test_snippet_and_headless_without_blender(self) -> None:
        code, text = self.call(audit_cli.main, "snippet", "--asset", "AST-001")
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith("# 3d-agents snippet:"))
        compile(text, "<snippet>", "exec")
        code, text = self.call(audit_cli.main, "run", "--asset", "AST-001")
        self.assertEqual(code, 3)  # No work file yet.

    def test_deliver_requires_an_intact_export(self) -> None:
        unity = self.tmp / "Game"
        (unity / "Assets").mkdir(parents=True)
        config = json.loads(self.workspace.workspace_file.read_text(encoding="utf-8"))
        config["unity_project"] = str(unity)
        self.workspace.workspace_file.write_text(json.dumps(config), encoding="utf-8")
        code, text = self.call(export_cli.main, "deliver", "--asset", "AST-001")
        self.assertEqual(code, 3)
        fbx = self.asset.folder("export") / "SM_Sword.fbx"
        fbx.write_bytes(b"FBX")
        import hashlib

        manifest = {"base_name": "SM_Sword", "class": "weapon", "files": [{"name": "SM_Sword.fbx", "sha256": hashlib.sha256(b"FBX").hexdigest(), "bytes": 3}]}
        (self.asset.folder("export") / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.asset.folder("textures") / "T_Sword_BaseMap.png").write_bytes(b"png")
        code, text = self.call(export_cli.main, "deliver", "--asset", "AST-001")
        self.assertEqual(code, 0, text)
        target = unity / "Assets" / "Art" / "Weapon" / "SM_Sword"
        self.assertTrue((target / "SM_Sword.fbx").is_file())
        self.assertTrue((target / "T_Sword_BaseMap.png").is_file())
        self.assertEqual(json.loads((target / "SM_Sword.art.json").read_text(encoding="utf-8"))["class"], "weapon")
        fbx.write_bytes(b"tampered")
        self.assertEqual(self.call(export_cli.main, "deliver", "--asset", "AST-001")[0], 3)

    def test_install_unity_keeps_customized_files(self) -> None:
        unity = self.tmp / "Game"
        (unity / "Assets").mkdir(parents=True)
        config = json.loads(self.workspace.workspace_file.read_text(encoding="utf-8"))
        config["unity_project"] = "Game"
        self.workspace.workspace_file.write_text(json.dumps(config), encoding="utf-8")
        code, text = self.call(export_cli.main, "install-unity")
        self.assertEqual(code, 0, text)
        script = unity / "Assets" / "Editor" / "ArtPipeline" / "ArtPipelinePostprocessor.cs"
        self.assertTrue(script.is_file())
        script.write_text("// customized", encoding="utf-8")
        self.assertEqual(self.call(export_cli.main, "install-unity")[0], 1)
        self.assertEqual(script.read_text(encoding="utf-8"), "// customized")
        self.assertEqual(self.call(export_cli.main, "install-unity", "--force")[0], 0)
        self.assertIn("ArtPipeline", script.read_text(encoding="utf-8"))

    def test_workspace_is_found_from_a_subfolder(self) -> None:
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        cwd = os.getcwd()
        try:
            os.chdir(self.asset.folder("work"))
            self.assertEqual(Workspace.find().project_dir, self.tmp)
        finally:
            os.chdir(cwd)




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
