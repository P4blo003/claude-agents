"""Statistics collector — runs INSIDE Blender (live through blender-mcp, or headless).

It measures what will be exported (the objects of the pipeline's export
collection, with modifiers evaluated and armatures in rest pose) and writes a
JSON file that ``audit/rules.py`` judges against the pipeline. It changes
nothing in the scene except temporarily switching armatures to rest pose,
which it restores.

Usage inside Blender::

    from threed_agents.blender import collect
    collect.run("/abs/art/pipeline.json", "/abs/art/assets/AST-001-x/reports/stats-....json", "AST-001")
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import json
import math
import os
from typing import Any, Iterable, Optional

# Third party (Blender):
import bpy  # type: ignore[import-not-found]

# Internal:
from .. import TOOL_VERSION, geometry
from ..atomic import write_json_atomic




# ==============================
# CONSTANTS
# ==============================

STATS_FORMAT = 1
_EXPORTABLE_TYPES = {"MESH", "ARMATURE", "EMPTY"}




# ==============================
# FUNCTIONS
# ==============================

def run(pipeline_path: str, out_path: str, asset_id: str) -> dict[str, Any]:
    """
    Collect the statistics of the open file and write them as JSON.

    Args:
        pipeline_path (str): ``art/pipeline.json`` (geometry settings and the export collection).
        out_path (str): Where to write the statistics.
        asset_id (str): The asset being measured (recorded, not checked here).

    Returns:
        dict[str, Any]: A short summary (objects, triangles, output path) for the caller to print.
    """
    with open(pipeline_path, "r", encoding="utf-8") as handle:
        pipeline = json.load(handle)
    stats = collect(pipeline, asset_id)
    write_json_atomic(_path(out_path), stats)
    tris = sum(o.get("mesh", {}).get("tris", 0) for o in stats["objects"])
    summary = {"stats": out_path, "objects": len(stats["objects"]), "tris_total": tris,
               "export_collection_found": stats["export_collection_found"], "dirty": stats["file"]["dirty"]}
    print(json.dumps(summary))
    return summary


def collect(pipeline: dict[str, Any], asset_id: str) -> dict[str, Any]:
    """
    Measure the export collection of the open file.

    Args:
        pipeline (dict[str, Any]): The pipeline JSON object.
        asset_id (str): The asset being measured.

    Returns:
        dict[str, Any]: The statistics (format ``STATS_FORMAT``).
    """
    geo = dict(pipeline["geometry"], weight_tolerance=float(pipeline["skinning"]["weight_tolerance"]))
    collection_name = pipeline["export"]["collection"]
    collection = bpy.data.collections.get(collection_name)
    objects = _collection_objects(collection) if collection else []
    scene = bpy.context.scene

    armatures = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    saved_pose = {a.name: a.data.pose_position for a in armatures}
    for arm in armatures:
        arm.data.pose_position = "REST"
    try:
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        object_stats = [_object_stats(obj, depsgraph, geo) for obj in objects]
    finally:
        for arm in armatures:
            arm.data.pose_position = saved_pose[arm.name]
        bpy.context.view_layer.update()

    used_materials = sorted({m for o in object_stats for m in o.get("mesh", {}).get("materials", []) if m})
    return {
        "format": STATS_FORMAT,
        "tool_version": TOOL_VERSION,
        "asset_id": asset_id,
        "collected_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "blender_version": bpy.app.version_string,
        "file": {
            "path": bpy.data.filepath,
            "name": os.path.basename(bpy.data.filepath),
            "dirty": bool(bpy.data.is_dirty),
        },
        "scene": {
            "unit_system": scene.unit_settings.system,
            "scale_length": scene.unit_settings.scale_length,
            "fps": scene.render.fps / (scene.render.fps_base or 1.0),
            "frame_start": scene.frame_start,
            "frame_end": scene.frame_end,
        },
        "export_collection": collection_name,
        "export_collection_found": collection is not None,
        "objects": object_stats,
        "materials": [_material_stats(bpy.data.materials[m]) for m in used_materials if m in bpy.data.materials],
        "actions": [_action_stats(a) for a in bpy.data.actions],
    }


def _collection_objects(collection: Any) -> list[Any]:
    """
    Objects of a collection and its children, without duplicates.

    Args:
        collection (bpy.types.Collection): The collection.

    Returns:
        list[bpy.types.Object]: The objects, by name.
    """
    return sorted(set(collection.all_objects), key=lambda o: o.name)


def _object_stats(obj: Any, depsgraph: Any, geo: dict[str, Any]) -> dict[str, Any]:
    """
    Measure one object.

    Args:
        obj (bpy.types.Object): The object.
        depsgraph (bpy.types.Depsgraph): Evaluated dependency graph.
        geo (dict[str, Any]): The pipeline's geometry section plus ``weight_tolerance``.

    Returns:
        dict[str, Any]: Its statistics.
    """
    location, rotation, scale = obj.matrix_basis.decompose()
    angle = rotation.angle if hasattr(rotation, "angle") else 0.0
    out: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "exportable_type": obj.type in _EXPORTABLE_TYPES,
        "parent": obj.parent.name if obj.parent else None,
        "parent_type": obj.parent_type if obj.parent else None,
        "location": [round(v, 6) for v in location],
        "rotation_angle_deg": round(math.degrees(angle), 6),
        "scale": [round(v, 6) for v in scale],
        "modifiers": [{"name": m.name, "type": m.type, "show_render": bool(m.show_render)} for m in getattr(obj, "modifiers", [])],
    }
    if obj.type == "MESH":
        out["mesh"] = _mesh_stats(obj, depsgraph, geo)
    elif obj.type == "ARMATURE":
        out["armature"] = _armature_stats(obj)
    return out


def _mesh_stats(obj: Any, depsgraph: Any, geo: dict[str, Any]) -> dict[str, Any]:
    """
    Measure a mesh object as it will be exported (modifiers applied, world space).

    Args:
        obj (bpy.types.Object): A mesh object.
        depsgraph (bpy.types.Depsgraph): Evaluated dependency graph.
        geo (dict[str, Any]): The pipeline's geometry section.

    Returns:
        dict[str, Any]: Topology, UV, material, skinning and size statistics.
    """
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        matrix = obj.matrix_world
        coords = [tuple(matrix @ v.co) for v in mesh.vertices]
        faces = [tuple(p.vertices) for p in mesh.polygons]
        edges = [tuple(e.vertices) for e in mesh.edges]
        world_areas = [geometry.polygon_area_3d([coords[v] for v in f]) for f in faces]
        kinds = geometry.face_kinds(faces)
        edge_info = geometry.edge_report(faces, edges)
        uv_layers = []
        for index, layer in enumerate(mesh.uv_layers):
            face_uvs = [[tuple(layer.data[li].uv) for li in p.loop_indices] for p in mesh.polygons]
            uv_layers.append(_uv_stats(layer.name, index, faces, face_uvs, world_areas, geo))
        slots = [s.material.name if s.material else None for s in obj.material_slots]
        used_slots = {p.material_index for p in mesh.polygons}
        mins = [min(c[i] for c in coords) for i in range(3)] if coords else [0.0, 0.0, 0.0]
        maxs = [max(c[i] for c in coords) for i in range(3)] if coords else [0.0, 0.0, 0.0]
        stats: dict[str, Any] = {
            "verts": len(mesh.vertices),
            "edges": len(mesh.edges),
            "faces": len(faces),
            "tris": geometry.triangle_count(faces),
            "quads": kinds["quads"],
            "ngons": kinds["ngons"],
            "boundary_edges": edge_info["boundary"],
            "multi_face_edges": edge_info["multi_face"],
            "loose_edges": edge_info["loose"],
            "loose_verts": geometry.loose_vertices(len(mesh.vertices), faces, edges),
            "duplicate_verts": geometry.duplicate_vertices(coords, float(geo["merge_distance_m"])),
            "degenerate_faces": sum(1 for a in world_areas if a <= float(geo["min_face_area_m2"])),
            "interior_faces": geometry.interior_faces(faces),
            "inconsistent_normals_edges": geometry.inconsistent_winding_edges(faces),
            "surface_area_m2": round(sum(world_areas), 6),
            "bounds_min": [round(v, 6) for v in mins],
            "bounds_max": [round(v, 6) for v in maxs],
            "custom_normals": bool(getattr(mesh, "has_custom_normals", False)),
            "uv_layers": uv_layers,
            "material_slots": slots,
            "materials": sorted({s for s in slots if s}),
            "empty_slots": sum(1 for s in slots if s is None),
            "unused_slots": sum(1 for i in range(len(slots)) if i not in used_slots),
            "shape_keys": [k.name for k in obj.data.shape_keys.key_blocks] if obj.data.shape_keys else [],
        }
    finally:
        evaluated.to_mesh_clear()
    stats["skin"] = _skin_stats(obj, geo)
    return stats


def _uv_stats(name: str, index: int, faces: list[tuple[int, ...]], face_uvs: list[list[tuple[float, float]]],
              world_areas: list[float], geo: dict[str, Any]) -> dict[str, Any]:
    """
    Measure one UV layer.

    Args:
        name (str): Layer name.
        index (int): Layer index (0 = UV0, 1 = UV2 in Unity).
        faces (list[tuple[int, ...]]): Faces.
        face_uvs (list[list[tuple[float, float]]]): UVs per face corner.
        world_areas (list[float]): Face areas in m².
        geo (dict[str, Any]): The pipeline's geometry section.

    Returns:
        dict[str, Any]: Islands, coverage, overlap, out-of-bounds faces and texel scale.
    """
    raster = geometry.uv_overlap(face_uvs, int(geo["uv_raster_resolution"]))
    texel = geometry.texel_stats(world_areas, [geometry.polygon_area_2d(uvs) for uvs in face_uvs])
    return {
        "name": name,
        "index": index,
        "islands": geometry.uv_islands(faces, face_uvs),
        "covered": round(raster["covered"], 5),
        "overlap": round(raster["overlap"], 5),
        "out_of_bounds_faces": geometry.uv_out_of_bounds(face_uvs),
        "texel_ratio": round(texel["ratio"], 6) if texel else None,
        "texel_variation": round(texel["variation"], 5) if texel else None,
    }


def _skin_stats(obj: Any, geo: dict[str, Any]) -> Optional[dict[str, Any]]:
    """
    Skinning statistics of a mesh deformed by an armature.

    Args:
        obj (bpy.types.Object): A mesh object.
        geo (dict[str, Any]): The pipeline's geometry section plus ``weight_tolerance``.

    Returns:
        Optional[dict[str, Any]]: None when no Armature modifier drives it.
    """
    modifier = next((m for m in obj.modifiers if m.type == "ARMATURE" and m.object), None)
    if modifier is None:
        return None
    deform = {b.name for b in modifier.object.data.bones if b.use_deform}
    names = {g.index: g.name for g in obj.vertex_groups}
    weights = [[(names.get(g.group, ""), g.weight) for g in v.groups] for v in obj.data.vertices]
    stats = geometry.weight_stats(weights, deform, float(geo["weight_tolerance"]))
    stats["armature"] = modifier.object.name
    stats["non_bone_groups"] = sorted(n for n in names.values() if n not in deform)
    return stats


def _armature_stats(obj: Any) -> dict[str, Any]:
    """
    Measure an armature.

    Args:
        obj (bpy.types.Object): An armature object.

    Returns:
        dict[str, Any]: Bone counts, deform hierarchy roots and names.
    """
    bones = obj.data.bones
    deform = [b for b in bones if b.use_deform]

    def deform_parent(bone: Any) -> Optional[Any]:
        parent = bone.parent
        while parent is not None and not parent.use_deform:
            parent = parent.parent
        return parent

    return {
        "bones": len(bones),
        "deform_bones": len(deform),
        "deform_names": sorted(b.name for b in deform),
        "deform_roots": sorted(b.name for b in deform if deform_parent(b) is None),
        "leaf_end_bones": sorted(b.name for b in bones if b.name.lower().endswith("_end")),
        "pose_position": obj.data.pose_position,
    }


def _material_stats(material: Any) -> dict[str, Any]:
    """
    Measure a material: the images its node tree uses.

    Args:
        material (bpy.types.Material): The material.

    Returns:
        dict[str, Any]: Name and images (size, color space, saved state).
    """
    images = []
    if material.use_nodes and material.node_tree:
        for node in material.node_tree.nodes:
            image = getattr(node, "image", None) if node.type == "TEX_IMAGE" else None
            if image is None:
                continue
            images.append({
                "name": image.name,
                "size": [int(image.size[0]), int(image.size[1])],
                "colorspace": image.colorspace_settings.name,
                "filepath": image.filepath,
                "packed": image.packed_file is not None,
                "saved": bool(image.filepath) and not image.is_dirty,
                "source": image.source,
            })
    return {"name": material.name, "users": material.users, "images": images}


def _fcurves(action: Any) -> Iterable[Any]:
    """
    F-curves of an action, for legacy and layered (Blender 4.4+) actions.

    Args:
        action (bpy.types.Action): The action.

    Returns:
        Iterable[bpy.types.FCurve]: Its F-curves.
    """
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", []):
                    yield from bag.fcurves
        return
    yield from getattr(action, "fcurves", [])


def _action_stats(action: Any) -> dict[str, Any]:
    """
    Measure an action (animation clip).

    Args:
        action (bpy.types.Action): The action.

    Returns:
        dict[str, Any]: Frame range, curve count and loop mismatch (largest difference between
        the first and last frame over all curves).
    """
    start, end = (float(action.frame_range[0]), float(action.frame_range[1]))
    curves = list(_fcurves(action))
    delta = 0.0
    for curve in curves:
        if len(curve.keyframe_points) >= 2:
            delta = max(delta, abs(curve.evaluate(start) - curve.evaluate(end)))
    return {
        "name": action.name,
        "frame_range": [start, end],
        "fcurves": len(curves),
        "keyframes": sum(len(c.keyframe_points) for c in curves),
        "users": action.users,
        "fake_user": bool(action.use_fake_user),
        "loop_delta": round(delta, 6),
    }


def _path(raw: str) -> Any:
    """
    Turn a string into a ``pathlib.Path`` (kept local so the module imports cleanly in Blender).

    Args:
        raw (str): The path.

    Returns:
        pathlib.Path: The path.
    """
    from pathlib import Path

    return Path(raw)
