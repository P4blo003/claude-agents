"""Starting points for ``art/pipeline.json``: one preset per target, chosen and adjusted at gate G1.

Budgets are for LOD0 and count **triangles** (what the GPU draws), summed over the
asset's render meshes (colliders excluded). Texel density is in pixels per meter.
The numbers are conservative defaults, not universal truths: the art director
proposes them, the user approves them, and from then on the audit enforces them.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import copy
from typing import Any




# ==============================
# CONSTANTS
# ==============================

PIPELINE_VERSION = 1

# Unity HumanBodyBones names. Naming deform bones exactly like this makes the Humanoid
# avatar map itself without manual work. These are Unity's required bones.
HUMANOID_REQUIRED_BONES = (
    "Hips", "Spine", "Chest", "Neck", "Head",
    "LeftUpperArm", "LeftLowerArm", "LeftHand",
    "RightUpperArm", "RightLowerArm", "RightHand",
    "LeftUpperLeg", "LeftLowerLeg", "LeftFoot",
    "RightUpperLeg", "RightLowerLeg", "RightFoot",
)

# Shared by every preset. Regexes use Python syntax and are matched against the whole name.
_COMMON: dict[str, Any] = {
    "version": PIPELINE_VERSION,
    "approved": False,
    "approved_decision": None,
    "engine": {"name": "Unity", "render_pipeline": "URP"},
    "units": {"system": "METRIC", "scale_length": 1.0, "reference_height_m": 1.8},
    "export": {
        "collection": "EXPORT",
        "format": "fbx",
        "axis_forward": "-Z",
        "axis_up": "Y",
        "animation": "embedded",
        "anim_simplify": 0.0,
    },
    "geometry": {
        "merge_distance_m": 0.0001,
        "min_face_area_m2": 1e-8,
        "allow_ngons": False,
        "allow_boundary_edges": True,
        "uv_raster_resolution": 256,
        "transform_tolerance": 0.0001,
        "lod_ratio_tolerance": 0.1,
    },
    "skinning": {
        "max_influences": 4,
        "max_bones": 120,
        "weight_tolerance": 0.001,
        "humanoid_bones": list(HUMANOID_REQUIRED_BONES),
    },
    "animation": {"fps": 30, "loop_tolerance": 0.0001},
    "texel": {"tolerance": 0.25, "max_variation": 0.35},
    "textures": {
        "power_of_two": True,
        "non_color_suffixes": ["_Normal", "_MetallicSmoothness", "_Occlusion", "_Mask"],
        "color_suffixes": ["_BaseMap", "_Emission"],
    },
    "naming": {
        "mesh": r"(SM|SK)_[A-Z][A-Za-z0-9]*(_[A-Za-z0-9]+)*?(_LOD\d)?",
        "collider": r"(SM|SK)_[A-Z][A-Za-z0-9]*(_[A-Za-z0-9]+)*_Collider(_\d+)?",
        "armature": r"(RIG_[A-Z][A-Za-z0-9]*|Armature)",
        "empty": r"(SOCKET|ROOT)_[A-Za-z0-9_]+",
        "material": r"M_[A-Z][A-Za-z0-9]*(_[A-Za-z0-9]+)*",
        "texture": r"T_[A-Z][A-Za-z0-9]*(_[A-Za-z0-9]+)*_(BaseMap|MetallicSmoothness|Normal|Occlusion|Emission|Mask)",
        "action": r"[A-Z][A-Za-z0-9]*_[A-Z][A-Za-z0-9]*(_[A-Za-z0-9]+)*",
    },
}

# Per class: tris_max (LOD0), lods (levels after LOD0), lod_ratios (LOD1.. as a fraction of LOD0),
# materials_max, texture_max (px), texel_density_px_m, uv2 (lightmap UVs required), skinned,
# humanoid, height_m [min, max] (sanity check of the scale), uv_overlap_max (UV0 fraction),
# tiling (UVs may leave 0–1: trim sheets and tiling materials).
_CLASS_FLAGS: dict[str, dict[str, Any]] = {
    "character_hero":      {"lods": 3, "materials_max": 3, "uv2": False, "skinned": True,  "humanoid": True,  "height_m": [1.2, 2.6], "uv_overlap_max": 0.02, "tiling": False},
    "character_npc":       {"lods": 3, "materials_max": 2, "uv2": False, "skinned": True,  "humanoid": True,  "height_m": [1.2, 2.6], "uv_overlap_max": 0.02, "tiling": False},
    "creature":            {"lods": 3, "materials_max": 2, "uv2": False, "skinned": True,  "humanoid": False, "height_m": [0.2, 12.0], "uv_overlap_max": 0.02, "tiling": False},
    "weapon":              {"lods": 2, "materials_max": 1, "uv2": False, "skinned": False, "humanoid": False, "height_m": [0.1, 3.0], "uv_overlap_max": 0.02, "tiling": False},
    "prop_small":          {"lods": 1, "materials_max": 1, "uv2": True,  "skinned": False, "humanoid": False, "height_m": [0.02, 1.5], "uv_overlap_max": 0.02, "tiling": False},
    "prop_large":          {"lods": 2, "materials_max": 2, "uv2": True,  "skinned": False, "humanoid": False, "height_m": [0.5, 8.0], "uv_overlap_max": 0.02, "tiling": False},
    "architecture_module": {"lods": 2, "materials_max": 2, "uv2": True,  "skinned": False, "humanoid": False, "height_m": [0.05, 12.0], "uv_overlap_max": 1.0, "tiling": True},
    "environment_large":   {"lods": 3, "materials_max": 4, "uv2": True,  "skinned": False, "humanoid": False, "height_m": [1.0, 120.0], "uv_overlap_max": 1.0, "tiling": True},
    "foliage":             {"lods": 2, "materials_max": 1, "uv2": False, "skinned": False, "humanoid": False, "height_m": [0.05, 30.0], "uv_overlap_max": 1.0, "tiling": False},
}

# Per preset and class: (tris_max, texture_max, texel_density_px_m).
_BUDGETS: dict[str, dict[str, tuple[int, int, int]]] = {
    "stylized-pc": {
        "character_hero": (25000, 2048, 512), "character_npc": (12000, 2048, 512), "creature": (20000, 2048, 512),
        "weapon": (3000, 1024, 512), "prop_small": (1500, 512, 512), "prop_large": (6000, 1024, 512),
        "architecture_module": (4000, 1024, 512), "environment_large": (20000, 2048, 256), "foliage": (2000, 1024, 512),
    },
    "realistic-pc-console": {
        "character_hero": (60000, 4096, 1024), "character_npc": (30000, 2048, 1024), "creature": (50000, 4096, 1024),
        "weapon": (12000, 2048, 1024), "prop_small": (4000, 1024, 1024), "prop_large": (15000, 2048, 1024),
        "architecture_module": (10000, 2048, 1024), "environment_large": (50000, 4096, 512), "foliage": (6000, 2048, 1024),
    },
    "mobile": {
        "character_hero": (8000, 1024, 256), "character_npc": (4000, 512, 256), "creature": (6000, 1024, 256),
        "weapon": (1500, 512, 256), "prop_small": (500, 256, 256), "prop_large": (2000, 512, 256),
        "architecture_module": (1500, 512, 256), "environment_large": (6000, 1024, 128), "foliage": (800, 512, 256),
    },
}

# Per-preset overrides of the shared sections.
_OVERRIDES: dict[str, dict[str, dict[str, Any]]] = {
    "stylized-pc": {},
    "realistic-pc-console": {"skinning": {"max_bones": 150}},
    "mobile": {"skinning": {"max_influences": 2, "max_bones": 60}},
}

# LOD1, LOD2, LOD3 as a fraction of LOD0 triangles.
_LOD_RATIOS = [0.5, 0.25, 0.12]

PRESETS = tuple(_BUDGETS)
ASSET_CLASSES = tuple(_CLASS_FLAGS)




# ==============================
# FUNCTIONS
# ==============================

def build_pipeline(preset: str) -> dict[str, Any]:
    """
    Build a full ``pipeline.json`` from a preset.

    Args:
        preset (str): One of ``PRESETS``.

    Returns:
        dict[str, Any]: The pipeline, ready to be written and adjusted.

    Raises:
        KeyError: Unknown preset.
    """
    if preset not in _BUDGETS:
        raise KeyError(f"unknown preset {preset!r}; choose one of: {', '.join(PRESETS)}")
    pipeline = copy.deepcopy(_COMMON)
    pipeline["preset"] = preset
    for section, values in _OVERRIDES[preset].items():
        pipeline[section].update(values)
    classes: dict[str, Any] = {}
    for name, flags in _CLASS_FLAGS.items():
        tris, texture, texel = _BUDGETS[preset][name]
        entry = {"tris_max": tris, "texture_max": texture, "texel_density_px_m": texel}
        entry.update(copy.deepcopy(flags))
        entry["lod_ratios"] = _LOD_RATIOS[: entry["lods"]]
        classes[name] = entry
    pipeline["classes"] = classes
    return pipeline
