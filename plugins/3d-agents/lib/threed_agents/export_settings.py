"""The FBX export settings for Unity, in one place (pure data: the tests read it without Blender).

Why these values:

* ``-Z`` forward / ``Y`` up with ``FBX_SCALE_ALL`` and unit scale applied: 1 Blender unit
  arrives as 1 Unity meter with scale 1. The Unity side enables *Bake Axis Conversion*
  (``unity/Editor/ArtPipeline``), so objects import with rotation 0 instead of -90° on X.
* ``use_armature_deform_only`` and no leaf bones: control and helper bones stay in Blender;
  Unity gets only the deform hierarchy, which is what the Humanoid avatar maps.
* ``mesh_smooth_type="FACE"`` with tangent space: custom/weighted normals survive and Unity
  receives MikkTSpace-compatible tangents, matching Blender's normal-map bakes.
* No embedded textures and ``path_mode="STRIP"``: textures travel as PNG files next to the FBX.
* Animation keyed on every frame without simplification by default (``anim_simplify`` in the
  pipeline): the animator cleans curves on purpose, the exporter does not do it blindly.
"""


# ==============================
# CONSTANTS
# ==============================

FBX_SETTINGS = {
    "use_selection": True,
    "object_types": {"MESH", "ARMATURE", "EMPTY"},
    "apply_unit_scale": True,
    "apply_scale_options": "FBX_SCALE_ALL",
    "global_scale": 1.0,
    "axis_forward": "-Z",
    "axis_up": "Y",
    "bake_space_transform": False,
    "use_mesh_modifiers": True,
    "use_mesh_modifiers_render": True,
    "mesh_smooth_type": "FACE",
    "use_tspace": True,
    "use_triangles": False,
    "use_custom_props": False,
    "add_leaf_bones": False,
    "primary_bone_axis": "Y",
    "secondary_bone_axis": "X",
    "use_armature_deform_only": True,
    "armature_nodetype": "NULL",
    "path_mode": "STRIP",
    "embed_textures": False,
    "bake_anim_use_nla_strips": False,
    "bake_anim_force_startend_keying": True,
    "bake_anim_step": 1.0,
}

# Unity's convention for animation-only files: <Model>@<Clip>.fbx.
SEPARATE_CLIP_PATTERN = "{base}@{clip}.fbx"
