"""Unity FBX export — runs INSIDE Blender (live through blender-mcp, or headless).

The export audits first, at the ``export`` stage (every rule at full severity),
and refuses to write anything when the audit has errors. Then it writes the
FBX file(s) into the asset's ``export/`` folder with ``FBX_SETTINGS`` and a
``manifest.json`` that the Unity importer (``unity/Editor/ArtPipeline``) reads.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import hashlib
import json
import re
from pathlib import Path
from typing import Any

# Third party (Blender):
import bpy  # type: ignore[import-not-found]

# Internal:
from .. import TOOL_VERSION
from ..assets.registry import now_iso
from ..atomic import write_json_atomic
from ..audit.report import audit_asset, new_report_path, render_summary
from ..audit.rules import COLLIDER_SUFFIX, LOD_SUFFIX
from ..export_settings import FBX_SETTINGS, SEPARATE_CLIP_PATTERN
from ..workspace import Workspace
from . import collect




# ==============================
# CLASSES
# ==============================

class ExportRefused(RuntimeError):
    """
    The audit found errors, so nothing was exported.
    """




# ==============================
# FUNCTIONS
# ==============================

def run(project_dir: str, asset_id: str) -> dict[str, Any]:
    """
    Audit and export the open file as the given asset.

    Args:
        project_dir (str): The project folder (parent of ``art/``).
        asset_id (str): The asset.

    Returns:
        dict[str, Any]: Summary with the files written (also printed as JSON).

    Raises:
        ExportRefused: The audit has errors (the summary is in the message).
        RuntimeError: Objects to export are hidden, or the FBX exporter is missing.
    """
    workspace = Workspace(Path(project_dir))
    asset = workspace.asset(asset_id)
    pipeline = json.loads(workspace.pipeline_file.read_text(encoding="utf-8"))
    stats = collect.collect(pipeline, asset.id)
    stats_path = new_report_path(asset, "stats")
    write_json_atomic(stats_path, stats)
    audit = audit_asset(workspace, asset, stats_path, stage="export")
    if not audit.result.passed:
        raise ExportRefused("export refused by the audit:\n" + render_summary(audit))
    if stats["file"]["dirty"]:
        raise ExportRefused("save the scene as a new work version before exporting (it has unsaved changes)")

    meta = asset.meta()
    objects = collect._collection_objects(bpy.data.collections[pipeline["export"]["collection"]])
    hidden = [o.name for o in objects if not o.visible_get()]
    if hidden:
        raise RuntimeError(f"objects to export are hidden or excluded from the view layer: {', '.join(hidden)}")
    base = _base_name(objects, meta)
    out_dir = asset.folder("export")
    out_dir.mkdir(parents=True, exist_ok=True)
    simplify = float(pipeline["export"].get("anim_simplify", 0.0))
    armature = next((o for o in objects if o.type == "ARMATURE"), None)
    actions = [a for a in bpy.data.actions if _action_fcurve_count(a)]
    files = []
    if pipeline["export"]["animation"] == "separate" and armature is not None and actions:
        files.append(_export(out_dir / f"{base}.fbx", objects, bake_anim=False))
        original = armature.animation_data.action if armature.animation_data else None
        armature.animation_data_create()
        try:
            for action in actions:
                armature.animation_data.action = action
                name = SEPARATE_CLIP_PATTERN.format(base=base, clip=action.name)
                files.append(_export(out_dir / name, [armature] + [o for o in objects if o.type == "MESH" and not COLLIDER_SUFFIX.search(o.name)],
                                     bake_anim=True, all_actions=False, simplify=simplify))
        finally:
            armature.animation_data.action = original
    else:
        files.append(_export(out_dir / f"{base}.fbx", objects, bake_anim=bool(actions and armature), all_actions=True, simplify=simplify))

    manifest = {
        "format": 1,
        "tool_version": TOOL_VERSION,
        "exported_at": now_iso(),
        "asset_id": asset.id,
        "name": meta.get("name"),
        "base_name": base,
        "class": meta.get("class"),
        "skinned": bool(meta.get("skinned")),
        "humanoid": bool(meta.get("humanoid")),
        "loops": meta.get("loops") or [],
        "uv2": any(len(o.data.uv_layers) > 1 for o in objects if o.type == "MESH"),
        "lods": sorted({int(m.group(1)) for o in objects if (m := LOD_SUFFIX.search(o.name))}),
        "colliders": sorted(o.name for o in objects if COLLIDER_SUFFIX.search(o.name)),
        "work_file": Path(bpy.data.filepath).name,
        "audit_report": audit.report_path.name,
        "blender_version": bpy.app.version_string,
        "files": files,
    }
    write_json_atomic(out_dir / "manifest.json", manifest)
    summary = {"exported": [f["name"] for f in files], "manifest": str(out_dir / "manifest.json"), "audit": audit.report_path.name}
    print(json.dumps(summary))
    return summary


def _base_name(objects: list[Any], meta: dict[str, Any]) -> str:
    """
    File name of the FBX: ``export_name`` in asset.json, else the first LOD0 render mesh without its LOD suffix.

    Args:
        objects (list[bpy.types.Object]): Objects to export.
        meta (dict[str, Any]): The asset's metadata.

    Returns:
        str: Base name without extension.
    """
    if meta.get("export_name"):
        return re.sub(r"[^A-Za-z0-9_]", "_", str(meta["export_name"]))
    meshes = [o.name for o in objects if o.type == "MESH" and not COLLIDER_SUFFIX.search(o.name)]
    lod0 = [n for n in meshes if not LOD_SUFFIX.search(n) or LOD_SUFFIX.search(n).group(1) == "0"]
    name = (lod0 or meshes or [o.name for o in objects])[0]
    return re.sub(r"[^A-Za-z0-9_]", "_", LOD_SUFFIX.sub("", name))


def _action_fcurve_count(action: Any) -> int:
    """
    Number of F-curves of an action.

    Args:
        action (bpy.types.Action): The action.

    Returns:
        int: Its F-curve count.
    """
    return sum(1 for _ in collect._fcurves(action))


def _export(path: Path, objects: list[Any], bake_anim: bool, all_actions: bool = True, simplify: float = 0.0) -> dict[str, Any]:
    """
    Write one FBX with the Unity settings.

    Args:
        path (Path): Target file.
        objects (list[bpy.types.Object]): Objects to include.
        bake_anim (bool): Whether to bake animation.
        all_actions (bool): Export every action as a take (embedded mode).
        simplify (float): Curve simplification factor (0 = none).

    Returns:
        dict[str, Any]: ``{name, sha256, bytes}`` of the file written.
    """
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    settings = dict(FBX_SETTINGS)
    settings.update({
        "bake_anim": bake_anim,
        "bake_anim_use_all_actions": all_actions,
        "bake_anim_use_all_bones": True,
        "bake_anim_simplify_factor": simplify,
    })
    result = bpy.ops.export_scene.fbx(filepath=str(path), **settings)
    if "FINISHED" not in result:
        raise RuntimeError(f"the FBX exporter did not finish ({result})")
    data = path.read_bytes()
    return {"name": path.name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
