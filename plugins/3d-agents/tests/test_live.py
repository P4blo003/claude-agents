"""Live tests against a real Blender (headless). Skipped unless THREED_AGENTS_LIVE=1 and Blender is found.

Run with:
    THREED_AGENTS_LIVE=1 BLENDER_BIN=/Applications/Blender.app/Contents/MacOS/Blender \\
    python3 -I -m unittest discover -s plugins/3d-agents/tests -t plugins/3d-agents/tests -p 'test_live.py'
"""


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
import subprocess
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401
from support import WorkspaceCase

# Internal:
from threed_agents.cli import audit as audit_cli
from threed_agents.cli import export as export_cli
from threed_agents.errors import BlenderError
from threed_agents.workspace import Workspace




# ==============================
# CONSTANTS
# ==============================

LIVE = os.environ.get("THREED_AGENTS_LIVE") == "1"

# A scene with known defects: unapplied scale, an n-gon, a duplicate and a loose vertex.
DEFECTS = r'''
import bpy, bmesh
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
col = bpy.data.collections.new("EXPORT")
bpy.context.scene.collection.children.link(col)
mesh = bpy.data.meshes.new("SM_Crate")
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=0.5)
pentagon = [bm.verts.new((1.0 + 0.2 * x, 0.2 * y, 0.0)) for x, y in ((0, 0), (1, 0), (1.3, 0.8), (0.5, 1.4), (-0.3, 0.8))]
bm.faces.new(pentagon)
bm.verts.ensure_lookup_table()
bm.verts.new(bm.verts[0].co.copy())
bm.verts.new((3.0, 3.0, 3.0))
bm.to_mesh(mesh)
bm.free()
obj = bpy.data.objects.new("SM_Crate", mesh)
col.objects.link(obj)
obj.scale = (2.0, 2.0, 2.0)
bpy.ops.wm.save_as_mainfile(filepath=OUT)
'''

# A clean, export-ready small prop: LOD0 and LOD1 cylinders, UV0 and UV2, one material with a saved texture.
CLEAN = r'''
import bpy
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
col = bpy.data.collections.new("EXPORT")
bpy.context.scene.collection.children.link(col)
layer = bpy.context.view_layer.layer_collection.children["EXPORT"]
bpy.context.view_layer.active_layer_collection = layer
image = bpy.data.images.new("T_Crate_BaseMap.png", 256, 256)
image.filepath_raw = TEXTURE
image.file_format = "PNG"
image.save()
material = bpy.data.materials.new("M_Crate")
material.use_nodes = True
node = material.node_tree.nodes.new("ShaderNodeTexImage")
node.image = image
material.node_tree.links.new(node.outputs["Color"], material.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
for name, sides in (("SM_Crate_LOD0", 16), ("SM_Crate_LOD1", 6)):
    bpy.ops.mesh.primitive_cylinder_add(vertices=sides, radius=0.25, depth=0.5, end_fill_type="TRIFAN", location=(0, 0, 0.25))
    obj = bpy.context.active_object
    obj.name = name
    obj.data.name = name
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    obj.data.uv_layers.new(name="UV2", do_init=True)
    obj.data.materials.append(material)
bpy.ops.wm.save_as_mainfile(filepath=OUT)
'''

# A skinned humanoid stand-in: Unity bone names, a mesh with 5 influences on some vertices,
# and a walk cycle whose last frame does not match the first.
CHARACTER = r'''
import bpy
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
col = bpy.data.collections.new("EXPORT")
bpy.context.scene.collection.children.link(col)
bpy.context.scene.render.fps = 30
arm_data = bpy.data.armatures.new("RIG_Knight")
rig = bpy.data.objects.new("RIG_Knight", arm_data)
col.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")
chain = [("Hips", None, 0.9, 1.0), ("Spine", "Hips", 1.0, 1.2), ("Chest", "Spine", 1.2, 1.4), ("Neck", "Chest", 1.4, 1.5), ("Head", "Neck", 1.5, 1.75)]
for side, x in (("Left", 1), ("Right", -1)):
    chain += [(side + "UpperArm", "Chest", 1.4, 1.4), (side + "LowerArm", side + "UpperArm", 1.4, 1.4), (side + "Hand", side + "LowerArm", 1.4, 1.4),
              (side + "UpperLeg", "Hips", 0.9, 0.5), (side + "LowerLeg", side + "UpperLeg", 0.5, 0.1), (side + "Foot", side + "LowerLeg", 0.1, 0.0)]
for index, (name, parent, z0, z1) in enumerate(chain):
    bone = arm_data.edit_bones.new(name)
    x = (0.15 if name.startswith("Left") else -0.15 if name.startswith("Right") else 0.0) * (1 + index % 3)
    bone.head = (x, 0.0, z0)
    bone.tail = (x, 0.0, z1 if z1 != z0 else z0 + 0.1)
    if parent:
        bone.parent = arm_data.edit_bones[parent]
bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.9))
body = bpy.context.active_object
body.name = "SK_Knight"
body.scale = (0.5, 0.3, 1.8)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
for c in list(body.users_collection):
    c.objects.unlink(body)
col.objects.link(body)
groups = [body.vertex_groups.new(name=n) for n in ("Hips", "Spine", "Chest", "Neck", "Head")]
for v in body.data.vertices:
    if v.index < 4:
        for g in groups:
            g.add([v.index], 0.2, "REPLACE")
    else:
        groups[0].add([v.index], 1.0, "REPLACE")
modifier = body.modifiers.new("Armature", "ARMATURE")
modifier.object = rig
body.parent = rig
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="POSE")
hips = rig.pose.bones["Hips"]
hips.rotation_mode = "XYZ"
for frame, angle in ((1, 0.0), (17, 0.3), (33, 0.2)):
    hips.rotation_euler = (angle, 0.0, 0.0)
    hips.keyframe_insert("rotation_euler", frame=frame)
bpy.ops.object.mode_set(mode="OBJECT")
rig.animation_data.action.name = "Knight_Walk"
rig.animation_data.action.use_fake_user = True
bpy.ops.wm.save_as_mainfile(filepath=OUT)
'''

# Re-import an FBX and print the root objects' rotation and dimensions.
REIMPORT = r'''
import bpy, json
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.import_scene.fbx(filepath=FBX, axis_forward="-Z", axis_up="Y")
out = {o.name: {"rotation": [round(v, 4) for v in o.rotation_euler], "dimensions": [round(v, 4) for v in o.dimensions]} for o in bpy.data.objects}
print(json.dumps(out))
'''




# ==============================
# CLASSES
# ==============================

@unittest.skipUnless(LIVE, "set THREED_AGENTS_LIVE=1 (and BLENDER_BIN if Blender is not in its usual place)")
class LiveBlenderTests(WorkspaceCase):
    """
    The collector, the audit and the export in a real headless Blender.
    """

    def setUp(self) -> None:
        super().setUp()
        try:
            self.blender = Workspace(self.tmp).blender_binary()
        except BlenderError as exc:
            self.skipTest(str(exc))

    def blender_script(self, script: str, **values: str) -> str:
        prelude = "".join(f"{key} = {value!r}\n" for key, value in values.items())
        result = subprocess.run([str(self.blender), "--background", "--factory-startup", "--python-exit-code", "1",
                                 "--python-expr", prelude + script], capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])
        return result.stdout

    def call(self, main: object, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(list(argv))  # type: ignore[operator]
        return code, out.getvalue()

    def latest_audit(self) -> dict:
        return json.loads(self.asset.latest_report("audit").read_text(encoding="utf-8"))

    def test_audit_finds_the_defects(self) -> None:
        self.set_meta(stage="mesh")
        self.blender_script(DEFECTS, OUT=str(self.asset.next_work()))
        code, text = self.call(audit_cli.main, "run", "--asset", "AST-001")
        self.assertEqual(code, 1, text)
        rules = {f["rule"] for f in self.latest_audit()["findings"] if f["severity"] == "error"}
        self.assertLessEqual({"transform.scale", "mesh.ngons", "mesh.duplicate_verts", "mesh.loose"}, rules)

    def test_clean_prop_exports_for_unity(self) -> None:
        self.set_meta(**{"class": "prop_small", "stage": "export"})
        texture = self.asset.folder("textures") / "T_Crate_BaseMap.png"
        self.blender_script(CLEAN, OUT=str(self.asset.next_work()), TEXTURE=str(texture))
        code, text = self.call(audit_cli.main, "run", "--asset", "AST-001")
        self.assertEqual(code, 0, text)
        code, text = self.call(export_cli.main, "run", "--asset", "AST-001")
        self.assertEqual(code, 0, text)
        manifest = json.loads((self.asset.folder("export") / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["lods"], [0, 1])
        fbx = self.asset.folder("export") / manifest["files"][0]["name"]
        output = self.blender_script(REIMPORT, FBX=str(fbx))
        imported = json.loads(next(line for line in reversed(output.splitlines()) if line.startswith("{")))
        lod0 = imported["SM_Crate_LOD0"]
        self.assertEqual(lod0["rotation"], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(lod0["dimensions"][2], 0.5, places=3)

    def test_character_rig_skin_and_clips_are_measured(self) -> None:
        self.set_meta(**{"class": "character_hero", "skinned": True, "humanoid": True, "loops": ["Knight_Walk"], "stage": "animation"})
        self.blender_script(CHARACTER, OUT=str(self.asset.next_work()))
        code, text = self.call(audit_cli.main, "run", "--asset", "AST-001")
        self.assertEqual(code, 1, text)
        stats = json.loads(self.asset.latest_report("stats").read_text(encoding="utf-8"))
        rig = next(o for o in stats["objects"] if o["type"] == "ARMATURE")["armature"]
        self.assertEqual((rig["deform_bones"], rig["deform_roots"]), (17, ["Hips"]))
        skin = next(o for o in stats["objects"] if o["name"] == "SK_Knight")["mesh"]["skin"]
        self.assertEqual((skin["max_influences"], skin["unweighted"]), (5, 0))
        action = next(a for a in stats["actions"] if a["name"] == "Knight_Walk")
        self.assertGreater(action["fcurves"], 0)
        self.assertAlmostEqual(action["loop_delta"], 0.2, places=3)
        errors = {f["rule"] for f in self.latest_audit()["findings"] if f["severity"] == "error"}
        self.assertLessEqual({"skin.influences", "anim.loop"}, errors)
        self.assertNotIn("rig.humanoid", errors)
        self.assertNotIn("rig.roots", errors)

    def test_export_is_refused_with_audit_errors(self) -> None:
        self.set_meta(stage="export")
        self.blender_script(DEFECTS, OUT=str(self.asset.next_work()))
        code, text = self.call(export_cli.main, "run", "--asset", "AST-001")
        self.assertEqual(code, 4, text)
        self.assertIn("refused", text)
        self.assertFalse((self.asset.folder("export") / "manifest.json").exists())




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
