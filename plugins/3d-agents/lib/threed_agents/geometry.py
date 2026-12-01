"""Pure mesh and UV measurements.

These functions take plain Python data (coordinates, faces as vertex-index lists,
UVs per face corner), so the same code runs inside Blender (fed by
``blender/collect.py``) and in the offline tests. Python 3.9 compatible, no bpy.

Conventions: ``faces`` is a list of vertex-index lists in winding order;
``face_uvs`` is, per face, the list of (u, v) of its corners in the same order.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import math
from collections import defaultdict
from typing import Iterable, Optional, Sequence

# Type aliases:
Vec3 = Sequence[float]
Vec2 = Sequence[float]
Face = Sequence[int]




# ==============================
# CLASSES
# ==============================

class _UnionFind:
    """
    Disjoint sets over ``0..n-1``.
    """

    def __init__(self, n: int) -> None:
        """
        Args:
            n (int): Number of elements.
        """
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        """
        Root of an element, with path halving.

        Args:
            x (int): The element.

        Returns:
            int: Its root.
        """
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        """
        Merge the sets of two elements.

        Args:
            a (int): First element.
            b (int): Second element.
        """
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra

    def count(self) -> int:
        """int: Number of disjoint sets."""
        return len({self.find(i) for i in range(len(self.parent))})




# ==============================
# FUNCTIONS — topology
# ==============================

def triangle_count(faces: Iterable[Face]) -> int:
    """
    Triangles after triangulation (what Unity draws).

    Args:
        faces (Iterable[Face]): Faces.

    Returns:
        int: Sum of ``corners - 2`` over the faces.
    """
    return sum(max(len(f) - 2, 0) for f in faces)


def face_kinds(faces: Iterable[Face]) -> dict[str, int]:
    """
    Count triangles, quads and n-gons.

    Args:
        faces (Iterable[Face]): Faces.

    Returns:
        dict[str, int]: ``{"tris", "quads", "ngons"}`` (faces, not triangles).
    """
    out = {"tris": 0, "quads": 0, "ngons": 0}
    for face in faces:
        out["tris" if len(face) == 3 else "quads" if len(face) == 4 else "ngons"] += 1
    return out


def edge_faces(faces: Sequence[Face]) -> dict[tuple[int, int], list[int]]:
    """
    Faces around each undirected edge.

    Args:
        faces (Sequence[Face]): Faces.

    Returns:
        dict[tuple[int, int], list[int]]: Sorted vertex pair → indices of the faces using it.
    """
    out: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, face in enumerate(faces):
        for a, b in zip(face, list(face[1:]) + [face[0]]):
            out[(a, b) if a < b else (b, a)].append(index)
    return out


def edge_report(faces: Sequence[Face], edges: Iterable[tuple[int, int]] = ()) -> dict[str, int]:
    """
    Classify edges by how many faces use them.

    Args:
        faces (Sequence[Face]): Faces.
        edges (Iterable[tuple[int, int]]): Every mesh edge, to find loose ones (optional).

    Returns:
        dict[str, int]: ``boundary`` (1 face), ``manifold`` (2), ``multi_face`` (3+), ``loose`` (0).
    """
    counts = edge_faces(faces)
    out = {"boundary": 0, "manifold": 0, "multi_face": 0, "loose": 0}
    for users in counts.values():
        out["boundary" if len(users) == 1 else "manifold" if len(users) == 2 else "multi_face"] += 1
    for a, b in edges:
        if ((a, b) if a < b else (b, a)) not in counts:
            out["loose"] += 1
    return out


def loose_vertices(vertex_count: int, faces: Iterable[Face], edges: Iterable[tuple[int, int]] = ()) -> int:
    """
    Vertices used by no face and no edge.

    Args:
        vertex_count (int): Number of vertices.
        faces (Iterable[Face]): Faces.
        edges (Iterable[tuple[int, int]]): Edges.

    Returns:
        int: Count of unused vertices.
    """
    used = {v for f in faces for v in f}
    used.update(v for e in edges for v in e)
    return sum(1 for i in range(vertex_count) if i not in used)


def interior_faces(faces: Sequence[Face]) -> int:
    """
    Faces whose every edge is shared by three or more faces (hidden inside the mesh).

    Same definition as Blender's *Select Interior Faces*.

    Args:
        faces (Sequence[Face]): Faces.

    Returns:
        int: Count of interior faces.
    """
    counts = edge_faces(faces)
    out = 0
    for face in faces:
        pairs = zip(face, list(face[1:]) + [face[0]])
        if all(len(counts[(a, b) if a < b else (b, a)]) > 2 for a, b in pairs):
            out += 1
    return out


def inconsistent_winding_edges(faces: Sequence[Face]) -> int:
    """
    Manifold edges whose two faces run in the same direction (one of them has a flipped normal).

    Args:
        faces (Sequence[Face]): Faces.

    Returns:
        int: Count of such edges.
    """
    directed: dict[tuple[int, int], int] = defaultdict(int)
    for face in faces:
        for a, b in zip(face, list(face[1:]) + [face[0]]):
            directed[(a, b)] += 1
    out = 0
    for (a, b), users in edge_faces(faces).items():
        if len(users) == 2 and (directed[(a, b)] == 2 or directed[(b, a)] == 2):
            out += 1
    return out


def duplicate_vertices(coords: Sequence[Vec3], distance: float) -> int:
    """
    Vertices that *Merge by Distance* would remove.

    Args:
        coords (Sequence[Vec3]): Vertex positions (world space, meters).
        distance (float): Merge distance.

    Returns:
        int: ``vertices - clusters`` among vertices closer than ``distance``.
    """
    if not coords or distance <= 0:
        return 0
    cell = distance
    grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    for index, (x, y, z) in enumerate(coords):
        grid[(math.floor(x / cell), math.floor(y / cell), math.floor(z / cell))].append(index)
    sets = _UnionFind(len(coords))
    limit = distance * distance
    for (cx, cy, cz), members in grid.items():
        neighbours = [
            j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
            for j in grid.get((cx + dx, cy + dy, cz + dz), ())
        ]
        for i in members:
            xi, yi, zi = coords[i]
            for j in neighbours:
                if j <= i:
                    continue
                xj, yj, zj = coords[j]
                if (xi - xj) ** 2 + (yi - yj) ** 2 + (zi - zj) ** 2 <= limit:
                    sets.union(i, j)
    return len(coords) - sets.count()




# ==============================
# FUNCTIONS — areas
# ==============================

def polygon_area_3d(points: Sequence[Vec3]) -> float:
    """
    Area of a planar or near-planar polygon (Newell's method).

    Args:
        points (Sequence[Vec3]): Corners in order.

    Returns:
        float: Area.
    """
    nx = ny = nz = 0.0
    count = len(points)
    for i in range(count):
        x1, y1, z1 = points[i]
        x2, y2, z2 = points[(i + 1) % count]
        nx += (y1 - y2) * (z1 + z2)
        ny += (z1 - z2) * (x1 + x2)
        nz += (x1 - x2) * (y1 + y2)
    return 0.5 * math.sqrt(nx * nx + ny * ny + nz * nz)


def polygon_area_2d(points: Sequence[Vec2], signed: bool = False) -> float:
    """
    Area of a 2D polygon (shoelace).

    Args:
        points (Sequence[Vec2]): Corners in order.
        signed (bool): Keep the sign (positive when counter-clockwise).

    Returns:
        float: Area.
    """
    total = 0.0
    count = len(points)
    for i in range(count):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % count]
        total += x1 * y2 - x2 * y1
    return total / 2 if signed else abs(total) / 2


def degenerate_faces(faces: Sequence[Face], coords: Sequence[Vec3], min_area: float) -> int:
    """
    Faces with (almost) zero area: they render nothing and break tangents.

    Args:
        faces (Sequence[Face]): Faces.
        coords (Sequence[Vec3]): Vertex positions (world space).
        min_area (float): Area threshold (m²).

    Returns:
        int: Count of degenerate faces.
    """
    return sum(1 for f in faces if polygon_area_3d([coords[v] for v in f]) <= min_area)




# ==============================
# FUNCTIONS — UVs
# ==============================

def uv_islands(faces: Sequence[Face], face_uvs: Sequence[Sequence[Vec2]], precision: int = 5) -> int:
    """
    Count UV islands: faces joined by edges whose UVs match on both sides.

    Args:
        faces (Sequence[Face]): Faces.
        face_uvs (Sequence[Sequence[Vec2]]): UVs per face corner.
        precision (int): Decimals used to compare UVs.

    Returns:
        int: Number of islands.
    """
    if not faces:
        return 0
    sets = _UnionFind(len(faces))
    seen: dict[tuple, int] = {}
    for index, (face, uvs) in enumerate(zip(faces, face_uvs)):
        corners = len(face)
        for k in range(corners):
            a, b = face[k], face[(k + 1) % corners]
            ua = (round(uvs[k][0], precision), round(uvs[k][1], precision))
            ub = (round(uvs[(k + 1) % corners][0], precision), round(uvs[(k + 1) % corners][1], precision))
            key = (a, ua, b, ub) if a < b else (b, ub, a, ua)
            if key in seen:
                sets.union(seen[key], index)
            else:
                seen[key] = index
    return sets.count()


def uv_out_of_bounds(face_uvs: Iterable[Sequence[Vec2]], eps: float = 1e-4) -> int:
    """
    Faces with a UV corner outside the 0–1 square.

    Args:
        face_uvs (Iterable[Sequence[Vec2]]): UVs per face corner.
        eps (float): Tolerance.

    Returns:
        int: Count of such faces.
    """
    low, high = -eps, 1 + eps
    return sum(1 for uvs in face_uvs if any(not (low <= u <= high and low <= v <= high) for u, v in uvs))


def uv_area(face_uvs: Iterable[Sequence[Vec2]]) -> float:
    """
    Total UV area (overlaps counted twice).

    Args:
        face_uvs (Iterable[Sequence[Vec2]]): UVs per face corner.

    Returns:
        float: Sum of face areas in UV space.
    """
    return sum(polygon_area_2d(uvs) for uvs in face_uvs)


def uv_overlap(face_uvs: Sequence[Sequence[Vec2]], resolution: int = 256) -> dict[str, float]:
    """
    Estimate overlapping UVs by rasterizing the faces on a grid.

    Each pixel center inside the 0–1 square is tested against every triangle;
    a pixel hit by two or more faces is overlapped. Shared edges never count
    twice because only pixel centers are tested with a half-open rule.

    Args:
        face_uvs (Sequence[Sequence[Vec2]]): UVs per face corner.
        resolution (int): Grid size.

    Returns:
        dict[str, float]: ``covered`` (fraction of the square used), ``overlap`` (fraction of the
        covered pixels hit more than once).
    """
    hits: dict[int, int] = defaultdict(int)
    step = 1.0 / resolution
    for uvs in face_uvs:
        for t in range(1, len(uvs) - 1):  # Fan triangulation; fine for convex UV faces.
            tri = (uvs[0], uvs[t], uvs[t + 1])
            for pixel in _raster_triangle(tri, resolution, step):
                hits[pixel] += 1
    covered = len(hits)
    overlapped = sum(1 for count in hits.values() if count > 1)
    return {
        "covered": covered / float(resolution * resolution),
        "overlap": overlapped / float(covered) if covered else 0.0,
    }


def _raster_triangle(tri: Sequence[Vec2], resolution: int, step: float) -> Iterable[int]:
    """
    Pixels whose centers fall inside a UV triangle (top-left rule, clipped to 0–1).

    Args:
        tri (Sequence[Vec2]): The three UV corners.
        resolution (int): Grid size.
        step (float): ``1 / resolution``.

    Yields:
        int: Pixel index ``y * resolution + x``.
    """
    (x0, y0), (x1, y1), (x2, y2) = tri
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    if abs(area) < 1e-14:
        return
    if area < 0:  # Make it counter-clockwise.
        x1, y1, x2, y2 = x2, y2, x1, y1
    min_x = max(int(math.floor(min(x0, x1, x2) / step)), 0)
    max_x = min(int(math.ceil(max(x0, x1, x2) / step)), resolution - 1)
    min_y = max(int(math.floor(min(y0, y1, y2) / step)), 0)
    max_y = min(int(math.ceil(max(y0, y1, y2) / step)), resolution - 1)
    edges = ((x0, y0, x1, y1), (x1, y1, x2, y2), (x2, y2, x0, y0))
    for py in range(min_y, max_y + 1):
        cy = (py + 0.5) * step
        for px in range(min_x, max_x + 1):
            cx = (px + 0.5) * step
            inside = True
            for ax, ay, bx, by in edges:
                w = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
                # Top-left rule: a center exactly on an edge belongs to one side only.
                if w < 0 or (w == 0 and not (ay == by and bx < ax or by < ay)):
                    inside = False
                    break
            if inside:
                yield py * resolution + px


def texel_stats(face_world_areas: Sequence[float], face_uv_areas: Sequence[float]) -> Optional[dict[str, float]]:
    """
    UV-to-world scale of a mesh: multiply by a texture size to get pixels per meter.

    Args:
        face_world_areas (Sequence[float]): Face areas in m² (world space).
        face_uv_areas (Sequence[float]): The same faces' areas in UV space.

    Returns:
        Optional[dict[str, float]]: ``ratio`` (sqrt of total UV area / world area, UV units per meter)
        and ``variation`` (area-weighted coefficient of variation of the per-face ratios: 0 means a
        perfectly uniform texel density); None when there is no measurable surface.
    """
    pairs = [(w, u) for w, u in zip(face_world_areas, face_uv_areas) if w > 1e-12]
    world = sum(w for w, _ in pairs)
    if world <= 0:
        return None
    ratio = math.sqrt(sum(u for _, u in pairs) / world)
    if ratio <= 0:
        return {"ratio": 0.0, "variation": 0.0}
    per_face = [(w, math.sqrt(u / w)) for w, u in pairs]
    mean = sum(w * r for w, r in per_face) / world
    variance = sum(w * (r - mean) ** 2 for w, r in per_face) / world
    return {"ratio": ratio, "variation": math.sqrt(variance) / mean if mean else 0.0}




# ==============================
# FUNCTIONS — skinning
# ==============================

def weight_stats(vertex_weights: Sequence[Sequence[tuple[str, float]]], deform_groups: set[str], tolerance: float) -> dict[str, int]:
    """
    Skinning quality of a mesh.

    Args:
        vertex_weights (Sequence[Sequence[tuple[str, float]]]): Per vertex, its (group name, weight) pairs.
        deform_groups (set[str]): Groups that are deform bones of the armature.
        tolerance (float): Allowed deviation of the weight sum from 1.

    Returns:
        dict[str, int]: ``max_influences`` (non-zero deform weights on one vertex), ``unweighted``
        (vertices with no deform weight), ``unnormalized`` (sum differs from 1), and
        ``influence_histogram`` (influence count → number of vertices).
    """
    out = {"max_influences": 0, "unweighted": 0, "unnormalized": 0}
    histogram: dict[int, int] = defaultdict(int)
    for weights in vertex_weights:
        deform = [w for name, w in weights if name in deform_groups and w > 1e-6]
        histogram[len(deform)] += 1
        out["max_influences"] = max(out["max_influences"], len(deform))
        if not deform:
            out["unweighted"] += 1
        elif abs(sum(deform) - 1.0) > tolerance:
            out["unnormalized"] += 1
    out["influence_histogram"] = dict(sorted(histogram.items()))  # type: ignore[assignment]
    return out
