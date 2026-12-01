"""Audit rules and the audit report: statistics + pipeline → findings."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import copy
import json
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import WorkspaceCase, clean_weapon_stats, obj, rules_of

# Internal:
from threed_agents.audit.report import audit_asset
from threed_agents.audit.rules import evaluate
from threed_agents.errors import StatsError, WorkspaceError
from threed_agents.pipeline.presets import HUMANOID_REQUIRED_BONES




# ==============================
# CLASSES
# ==============================

class RuleTests(WorkspaceCase):
    """
    Each defect triggers its rule; a clean asset passes; severity follows the stage.
    """

    def audit(self, stats: dict, stage: str = "export", **meta: object) -> object:
        base = self.asset.meta()
        base.update(meta)
        return evaluate(stats, self.pipeline, base, stage)

    def test_clean_weapon_passes_at_export(self) -> None:
        result = self.audit(clean_weapon_stats())
        self.assertTrue(result.passed, [f.render() for f in result.errors])
        self.assertEqual(result.totals["lod_tris"], {"LOD0": 2400, "LOD1": 1150, "LOD2": 560})
        self.assertEqual(result.totals["size_m"], 1.1)
        self.assertEqual(result.warnings, [])

    def test_missing_export_collection_stops_the_audit(self) -> None:
        stats = clean_weapon_stats()
        stats["export_collection_found"] = False
        result = self.audit(stats)
        self.assertEqual(rules_of(result), {"export.collection"})

    def test_topology_defects(self) -> None:
        stats = clean_weapon_stats()
        mesh = obj(stats, "SM_Sword_LOD0")["mesh"]
        mesh.update(ngons=3, duplicate_verts=12, loose_verts=2, interior_faces=1, inconsistent_normals_edges=4, degenerate_faces=1, multi_face_edges=2)
        result = self.audit(stats)
        self.assertLessEqual(
            {"mesh.ngons", "mesh.duplicate_verts", "mesh.loose", "mesh.interior_faces", "mesh.inconsistent_normals", "mesh.degenerate", "mesh.multi_face_edges"},
            rules_of(result),
        )

    def test_budget_and_lod_chain(self) -> None:
        stats = clean_weapon_stats()
        obj(stats, "SM_Sword_LOD0")["mesh"]["tris"] = 3500
        obj(stats, "SM_Sword_LOD1")["mesh"]["tris"] = 2500
        stats["objects"] = [o for o in stats["objects"] if o["name"] != "SM_Sword_LOD2"]
        result = self.audit(stats)
        self.assertLessEqual({"budget.tris", "lod.ratio", "lod.missing"}, rules_of(result))

    def test_budget_is_a_warning_during_blockout_and_lods_are_not_required(self) -> None:
        stats = clean_weapon_stats()
        obj(stats, "SM_Sword_LOD0")["mesh"]["tris"] = 3500
        stats["objects"] = [o for o in stats["objects"] if o["name"] in ("SM_Sword_LOD0",)]
        result = self.audit(stats, stage="blockout")
        self.assertIn("budget.tris", rules_of(result, "warning"))
        self.assertNotIn("lod.missing", rules_of(result) | rules_of(result, "warning"))
        self.assertTrue(result.passed)

    def test_transforms_and_pivot(self) -> None:
        stats = clean_weapon_stats()
        lod0 = obj(stats, "SM_Sword_LOD0")
        lod0.update(scale=[2.0, 2.0, 2.0], rotation_angle_deg=90.0, location=[1.0, 0.0, 0.0])
        result = self.audit(stats)
        self.assertLessEqual({"transform.scale", "transform.rotation"}, rules_of(result))
        self.assertIn("transform.pivot", rules_of(result, "warning"))
        obj(stats, "SM_Sword_LOD1")["scale"] = [-1.0, 1.0, 1.0]
        self.assertIn("transform.negative_scale", rules_of(self.audit(stats)))

    def test_units_naming_and_object_types(self) -> None:
        stats = clean_weapon_stats()
        stats["scene"]["scale_length"] = 0.01
        stats["objects"].append({"name": "Camera", "type": "CAMERA", "exportable_type": False, "parent": None, "location": [0, 0, 0],
                                 "rotation_angle_deg": 0, "scale": [1, 1, 1], "modifiers": []})
        obj(stats, "SM_Sword_LOD1")["name"] = "Cube.001"
        result = self.audit(stats)
        self.assertLessEqual({"scene.units", "export.object_type", "naming.object"}, rules_of(result))

    def test_uv_rules(self) -> None:
        stats = clean_weapon_stats()
        uv0 = obj(stats, "SM_Sword_LOD0")["mesh"]["uv_layers"][0]
        uv0.update(overlap=0.2, out_of_bounds_faces=5, texel_ratio=1.5, texel_variation=0.8)
        result = self.audit(stats)
        self.assertIn("uv.out_of_bounds", rules_of(result))
        self.assertLessEqual({"uv.overlap", "texel.density", "texel.uniformity"}, rules_of(result, "warning"))
        obj(stats, "SM_Sword_LOD1")["mesh"]["uv_layers"] = []
        self.assertIn("uv.missing", rules_of(self.audit(stats)))

    def test_lightmap_uv2_for_static_classes(self) -> None:
        self.set_meta(**{"class": "prop_large"})
        stats = clean_weapon_stats()
        result = self.audit(stats)
        self.assertIn("uv.lightmap_missing", rules_of(result))
        for name in ("SM_Sword_LOD0", "SM_Sword_LOD1", "SM_Sword_LOD2"):
            layers = obj(stats, name)["mesh"]["uv_layers"]
            layers.append(dict(layers[0], name="UV2", index=1, overlap=0.05))
        self.assertIn("uv.lightmap_invalid", rules_of(self.audit(stats)))

    def test_materials_and_textures(self) -> None:
        stats = clean_weapon_stats()
        mesh = obj(stats, "SM_Sword_LOD0")["mesh"]
        mesh.update(materials=["M_Sword", "M_Gem"], empty_slots=1, unused_slots=1)
        stats["materials"].append({"name": "M_Gem", "users": 1, "images": []})
        images = stats["materials"][0]["images"]
        images[0].update(size=[4096, 4096])
        images[1].update(colorspace="sRGB")
        images[2].update(name="metal.png", size=[1000, 1000], saved=False)
        result = self.audit(stats)
        self.assertLessEqual(
            {"budget.materials", "material.empty_slot", "material.unused_slot", "texture.size", "texture.colorspace",
             "texture.power_of_two", "naming.texture", "texture.unsaved"},
            rules_of(result),
        )

    def test_scale_sanity(self) -> None:
        stats = clean_weapon_stats()
        for o in stats["objects"]:
            if "mesh" in o:
                o["mesh"]["bounds_max"] = [5.0, 5.0, 110.0]
        self.assertIn("scale.size", rules_of(self.audit(stats)))

    def test_bad_stats_are_rejected(self) -> None:
        with self.assertRaises(StatsError):
            self.audit({"format": 99})


class CharacterRuleTests(WorkspaceCase):
    """
    Rig, skinning and animation rules on a humanoid character.
    """

    def character(self) -> dict:
        self.set_meta(**{"class": "character_hero", "skinned": True, "humanoid": True, "loops": ["Knight_Walk"]})
        stats = clean_weapon_stats()
        stats["objects"] = []
        body = copy.deepcopy(obj(clean_weapon_stats(), "SM_Sword_LOD0"))
        body["name"] = "SK_Knight"
        body["mesh"].update(tris=18000, bounds_min=[-0.4, -0.2, 0.0], bounds_max=[0.4, 0.2, 1.8])
        body["mesh"]["skin"] = {"max_influences": 4, "unweighted": 0, "unnormalized": 0, "armature": "RIG_Knight", "non_bone_groups": []}
        stats["objects"].append(body)
        for level, tris in ((1, 9000), (2, 4500), (3, 2100)):
            lod = copy.deepcopy(body)
            lod["name"] = f"SK_Knight_LOD{level}"
            lod["mesh"]["tris"] = tris
            stats["objects"].append(lod)
        stats["objects"].append({
            "name": "RIG_Knight", "type": "ARMATURE", "exportable_type": True, "parent": None, "location": [0, 0, 0],
            "rotation_angle_deg": 0, "scale": [1, 1, 1], "modifiers": [],
            "armature": {"bones": 90, "deform_bones": 60, "deform_names": list(HUMANOID_REQUIRED_BONES) + ["UpperChest"],
                         "deform_roots": ["Hips"], "leaf_end_bones": [], "pose_position": "POSE"},
        })
        stats["actions"] = [{"name": "Knight_Walk", "frame_range": [1.0, 33.0], "fcurves": 180, "keyframes": 900, "users": 1, "fake_user": True, "loop_delta": 0.0}]
        return stats

    def test_clean_character_passes(self) -> None:
        stats = self.character()
        result = evaluate(stats, self.pipeline, self.asset.meta(), "export")
        self.assertTrue(result.passed, [f.render() for f in result.errors])

    def test_rig_and_skin_defects(self) -> None:
        stats = self.character()
        rig = obj(stats, "RIG_Knight")["armature"]
        rig.update(deform_bones=200, deform_roots=["Hips", "IK_Foot_L"], deform_names=["Hips", "Spine"], leaf_end_bones=["Head_end"])
        obj(stats, "SK_Knight")["mesh"]["skin"].update(max_influences=6, unnormalized=10, unweighted=3)
        obj(stats, "SK_Knight_LOD1")["mesh"]["skin"] = None
        result = evaluate(stats, self.pipeline, self.asset.meta(), "rig")
        self.assertLessEqual(
            {"rig.bones", "rig.roots", "rig.humanoid", "skin.influences", "skin.unnormalized", "skin.unweighted", "skin.unbound"},
            rules_of(result),
        )
        self.assertIn("rig.leaf_bones", rules_of(result, "warning"))

    def test_rig_rules_wait_for_the_rig_stage(self) -> None:
        stats = self.character()
        obj(stats, "SK_Knight")["mesh"]["skin"]["max_influences"] = 6
        result = evaluate(stats, self.pipeline, self.asset.meta(), "surfacing")
        self.assertNotIn("skin.influences", rules_of(result) | rules_of(result, "warning"))

    def test_animation_rules(self) -> None:
        stats = self.character()
        stats["scene"]["fps"] = 24.0
        stats["actions"][0].update(loop_delta=0.3)
        stats["actions"].append({"name": "walk cycle", "frame_range": [1.0, 20.5], "fcurves": 10, "keyframes": 20, "users": 1, "fake_user": False, "loop_delta": 0.0})
        self.set_meta(loops=["Knight_Walk", "Knight_Run"])
        result = evaluate(stats, self.pipeline, self.asset.meta(), "animation")
        self.assertLessEqual({"anim.fps", "anim.loop", "naming.action", "anim.subframe_range", "anim.loop_missing"}, rules_of(result))


class ReportTests(WorkspaceCase):
    """
    audit_asset: provenance checks and the written report.
    """

    def test_report_is_written_and_indexed(self) -> None:
        work = self.touch_work(1)
        self.set_meta(stage="export")
        self.write_stats(clean_weapon_stats(work_file=str(work)))
        run = audit_asset(self.workspace, self.asset)
        self.assertTrue(run.result.passed)
        report = json.loads(run.report_path.read_text(encoding="utf-8"))
        self.assertEqual((report["work_file"], report["passed"], report["stage"]), (work.name, True, "export"))
        self.assertEqual(report["pipeline_sha256"], self.pipeline.sha256)
        self.assertIn("✔", self.workspace.index_file.read_text(encoding="utf-8"))

    def test_provenance(self) -> None:
        old = self.touch_work(1)
        self.touch_work(2)
        self.write_stats(clean_weapon_stats(asset_id="AST-009", work_file=str(old)))
        run = audit_asset(self.workspace, self.asset, stage="export")
        self.assertIn("audit.asset_mismatch", rules_of(run.result))
        self.assertIn("audit.not_latest_work", rules_of(run.result, "warning"))

    def test_no_statistics_yet(self) -> None:
        with self.assertRaises(WorkspaceError):
            audit_asset(self.workspace, self.asset)




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
