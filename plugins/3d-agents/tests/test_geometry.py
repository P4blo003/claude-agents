"""Pure mesh and UV measurements (the same code that runs inside Blender)."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import unittest

# Local (sets up the import path, so it goes first):
import support  # noqa: F401

# Internal:
from threed_agents import geometry




# ==============================
# CONSTANTS
# ==============================

# A unit cube: 8 vertices, 6 outward-facing quads.
CUBE_VERTS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
CUBE_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]




# ==============================
# CLASSES
# ==============================

class TopologyTests(unittest.TestCase):
    """
    Triangles, edges, loose and interior geometry, winding, duplicates.
    """

    def test_triangles_count_what_unity_draws(self) -> None:
        self.assertEqual(geometry.triangle_count(CUBE_FACES), 12)
        self.assertEqual(geometry.triangle_count([(0, 1, 2, 3, 4)]), 3)
        self.assertEqual(geometry.face_kinds([(0, 1, 2), (0, 1, 2, 3), (0, 1, 2, 3, 4)]), {"tris": 1, "quads": 1, "ngons": 1})

    def test_closed_cube_is_manifold_and_consistent(self) -> None:
        report = geometry.edge_report(CUBE_FACES)
        self.assertEqual(report, {"boundary": 0, "manifold": 12, "multi_face": 0, "loose": 0})
        self.assertEqual(geometry.inconsistent_winding_edges(CUBE_FACES), 0)
        self.assertEqual(geometry.interior_faces(CUBE_FACES), 0)

    def test_flipped_face_is_detected(self) -> None:
        faces = list(CUBE_FACES)
        faces[1] = tuple(reversed(faces[1]))
        self.assertEqual(geometry.inconsistent_winding_edges(faces), 4)

    def test_interior_face_and_multi_face_edges(self) -> None:
        # Two cubes sharing the face x=1 keep it inside: every edge of it has 3+ faces.
        verts = CUBE_VERTS + [(2, 0, 0), (2, 1, 0), (2, 0, 1), (2, 1, 1)]
        right = [(1, 8, 9, 2), (5, 6, 11, 10), (1, 5, 10, 8), (8, 10, 11, 9), (9, 11, 6, 2)]
        faces = CUBE_FACES + right
        self.assertEqual(geometry.interior_faces(faces), 1)
        self.assertEqual(geometry.edge_report(faces)["multi_face"], 4)
        self.assertEqual(len(verts), 12)

    def test_loose_geometry_and_open_plane(self) -> None:
        self.assertEqual(geometry.loose_vertices(5, [(0, 1, 2, 3)]), 1)
        report = geometry.edge_report([(0, 1, 2, 3)], edges=[(0, 1), (3, 4)])
        self.assertEqual((report["boundary"], report["loose"]), (4, 1))

    def test_duplicates_are_what_merge_by_distance_removes(self) -> None:
        coords = [(0, 0, 0), (0.00005, 0, 0), (0, 0.00005, 0), (1, 0, 0), (1.0002, 0, 0)]
        self.assertEqual(geometry.duplicate_vertices(coords, 0.0001), 2)
        self.assertEqual(geometry.duplicate_vertices(coords, 0.0), 0)
        self.assertEqual(geometry.duplicate_vertices(CUBE_VERTS, 0.0001), 0)

    def test_degenerate_faces(self) -> None:
        coords = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0)]
        self.assertEqual(geometry.degenerate_faces([(0, 1, 2), (0, 1, 3)], coords, 1e-8), 1)
        self.assertAlmostEqual(geometry.polygon_area_3d([(0, 0, 0), (2, 0, 0), (2, 3, 0), (0, 3, 0)]), 6.0)


class UVTests(unittest.TestCase):
    """
    Islands, bounds, overlap and texel density.
    """

    def test_islands_follow_shared_uv_edges(self) -> None:
        faces = [(0, 1, 2, 3), (1, 4, 5, 2)]
        joined = [[(0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)], [(0.5, 0), (1, 0), (1, 0.5), (0.5, 0.5)]]
        split = [[(0, 0), (0.5, 0), (0.5, 0.5), (0, 0.5)], [(0.6, 0), (1, 0), (1, 0.5), (0.6, 0.5)]]
        self.assertEqual(geometry.uv_islands(faces, joined), 1)
        self.assertEqual(geometry.uv_islands(faces, split), 2)

    def test_adjacent_faces_do_not_overlap_but_stacked_ones_do(self) -> None:
        left = [(0.0, 0.0), (0.5, 0.0), (0.5, 0.5), (0.0, 0.5)]
        right = [(0.5, 0.0), (1.0, 0.0), (1.0, 0.5), (0.5, 0.5)]
        result = geometry.uv_overlap([left, right], 64)
        self.assertAlmostEqual(result["covered"], 0.5, places=2)
        self.assertEqual(result["overlap"], 0.0)
        stacked = geometry.uv_overlap([left, left], 64)
        self.assertAlmostEqual(stacked["overlap"], 1.0)
        # Opposite winding (a mirrored island) still overlaps.
        self.assertAlmostEqual(geometry.uv_overlap([left, list(reversed(left))], 64)["overlap"], 1.0)

    def test_out_of_bounds_faces(self) -> None:
        self.assertEqual(geometry.uv_out_of_bounds([[(0, 0), (1, 0), (1, 1)], [(0, 0), (1.5, 0), (1, 1)]]), 1)

    def test_texel_density_ratio_and_uniformity(self) -> None:
        # Two 1 m² faces, each using a quarter of the UV square: 0.5 UV per meter → 512 px/m at 1024 px.
        uniform = geometry.texel_stats([1.0, 1.0], [0.25, 0.25])
        self.assertAlmostEqual(uniform["ratio"], 0.5)
        self.assertAlmostEqual(uniform["variation"], 0.0)
        uneven = geometry.texel_stats([1.0, 1.0], [0.36, 0.04])
        self.assertGreater(uneven["variation"], 0.4)
        self.assertIsNone(geometry.texel_stats([0.0], [0.1]))


class SkinTests(unittest.TestCase):
    """
    Influences, normalization and unweighted vertices.
    """

    def test_weight_stats(self) -> None:
        deform = {"Hips", "Spine", "Chest", "Neck", "Head"}
        vertices = [
            [("Hips", 1.0)],
            [("Hips", 0.5), ("Spine", 0.5)],
            [("Hips", 0.2), ("Spine", 0.2), ("Chest", 0.2), ("Neck", 0.2), ("Head", 0.2)],
            [("Hips", 0.5), ("Spine", 0.3)],
            [("mask", 1.0)],
        ]
        stats = geometry.weight_stats(vertices, deform, 0.001)
        self.assertEqual(stats["max_influences"], 5)
        self.assertEqual(stats["unnormalized"], 1)
        self.assertEqual(stats["unweighted"], 1)
        self.assertEqual(stats["influence_histogram"], {0: 1, 1: 1, 2: 2, 5: 1})




# ==============================
# MAIN
# ==============================

if __name__ == "__main__":
    unittest.main()
