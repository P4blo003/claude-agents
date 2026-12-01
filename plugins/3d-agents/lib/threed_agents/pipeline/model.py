"""Reading and validating ``art/pipeline.json``.

The file stays a plain JSON object so the user can edit it; ``Pipeline`` gives
typed access and ``validate`` rejects anything the audit could not apply.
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

# Internal:
from ..errors import PipelineError
from .presets import PIPELINE_VERSION




# ==============================
# CONSTANTS
# ==============================

_CLASS_NUMBERS = ("tris_max", "texture_max", "texel_density_px_m", "materials_max", "lods")
_CLASS_FLAGS = ("uv2", "skinned", "humanoid", "tiling")
_NAMING_KEYS = ("mesh", "collider", "armature", "empty", "material", "texture", "action")
_CLASS_NAME = re.compile(r"^[a-z][a-z0-9_]*$")




# ==============================
# CLASSES
# ==============================

class Pipeline:
    """
    A validated pipeline.

    Attributes:
        data (dict[str, Any]): The JSON object.
        sha256 (str): Hash of the file's bytes (recorded in audits to detect stale ones).
    """

    def __init__(self, data: dict[str, Any], sha256: str = "") -> None:
        """
        Args:
            data (dict[str, Any]): The JSON object (validated here).
            sha256 (str): Hash of the source file, if read from disk.

        Raises:
            PipelineError: The pipeline is invalid.
        """
        problems = validate(data)
        if problems:
            raise PipelineError("invalid pipeline.json:\n- " + "\n- ".join(problems))
        self.data = data
        self.sha256 = sha256

    @classmethod
    def load(cls, path: Path) -> "Pipeline":
        """
        Read and validate a pipeline file.

        Args:
            path (Path): ``art/pipeline.json``.

        Returns:
            Pipeline: The pipeline.

        Raises:
            PipelineError: Missing, not JSON, or invalid.
        """
        try:
            raw = Path(path).read_bytes()
        except FileNotFoundError:
            raise PipelineError(f"{path} is missing; run `art-asset init --preset <preset>`") from None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PipelineError(f"{path} is not valid JSON ({exc})") from None
        if not isinstance(data, dict):
            raise PipelineError(f"{path} must be a JSON object")
        return cls(data, hashlib.sha256(raw).hexdigest())

    def section(self, name: str) -> dict[str, Any]:
        """
        One top-level section.

        Args:
            name (str): ``geometry``, ``skinning``...

        Returns:
            dict[str, Any]: The section.
        """
        return self.data[name]

    @property
    def classes(self) -> dict[str, dict[str, Any]]:
        """dict[str, dict[str, Any]]: Budgets by asset class."""
        return self.data["classes"]

    def asset_class(self, name: str) -> dict[str, Any]:
        """
        Budgets of one asset class.

        Args:
            name (str): The class.

        Returns:
            dict[str, Any]: Its budgets.

        Raises:
            PipelineError: The class is not defined.
        """
        try:
            return self.classes[name]
        except KeyError:
            raise PipelineError(f"asset class {name!r} is not defined in pipeline.json (classes: {', '.join(self.classes)})") from None

    @property
    def export_collection(self) -> str:
        """str: The collection whose objects are exported and audited."""
        return str(self.data["export"]["collection"])

    @property
    def approved(self) -> bool:
        """bool: Whether the user approved the pipeline at G1."""
        return bool(self.data.get("approved"))




# ==============================
# FUNCTIONS
# ==============================

def validate(data: dict[str, Any]) -> list[str]:
    """
    Check a pipeline object.

    Args:
        data (dict[str, Any]): The JSON object.

    Returns:
        list[str]: Problems found (empty when valid).
    """
    problems: list[str] = []
    if data.get("version") != PIPELINE_VERSION:
        problems.append(f"version must be {PIPELINE_VERSION}")
    for section in ("units", "export", "geometry", "skinning", "animation", "texel", "textures", "naming", "classes"):
        if not isinstance(data.get(section), dict):
            problems.append(f"section {section!r} is missing or is not an object")
    if problems:
        return problems
    units = data["units"]
    if units.get("system") != "METRIC" or not _positive(units.get("scale_length")):
        problems.append("units: system must be METRIC and scale_length a positive number")
    if not isinstance(data["export"].get("collection"), str) or not data["export"]["collection"]:
        problems.append("export.collection must be a collection name")
    if data["export"].get("animation") not in ("embedded", "separate"):
        problems.append("export.animation must be 'embedded' or 'separate'")
    for key in ("merge_distance_m", "min_face_area_m2", "transform_tolerance", "lod_ratio_tolerance"):
        if not _non_negative(data["geometry"].get(key)):
            problems.append(f"geometry.{key} must be a number >= 0")
    resolution = data["geometry"].get("uv_raster_resolution")
    if not isinstance(resolution, int) or not 32 <= resolution <= 2048:
        problems.append("geometry.uv_raster_resolution must be an integer between 32 and 2048")
    skinning = data["skinning"]
    if not isinstance(skinning.get("max_influences"), int) or not 1 <= skinning["max_influences"] <= 8:
        problems.append("skinning.max_influences must be an integer from 1 to 8")
    if not isinstance(skinning.get("max_bones"), int) or skinning["max_bones"] < 1:
        problems.append("skinning.max_bones must be a positive integer")
    if not isinstance(skinning.get("humanoid_bones"), list):
        problems.append("skinning.humanoid_bones must be a list of bone names")
    if not _positive(data["animation"].get("fps")):
        problems.append("animation.fps must be a positive number")
    for key, value in data["naming"].items():
        try:
            re.compile(str(value))
        except re.error as exc:
            problems.append(f"naming.{key} is not a valid regex ({exc})")
    for key in _NAMING_KEYS:
        if key not in data["naming"]:
            problems.append(f"naming.{key} is missing")
    if not data["classes"]:
        problems.append("classes must define at least one asset class")
    for name, entry in data["classes"].items():
        problems += _class_problems(name, entry)
    return problems


def _class_problems(name: str, entry: Any) -> list[str]:
    """
    Check one asset class.

    Args:
        name (str): Class name.
        entry (Any): Its budgets.

    Returns:
        list[str]: Problems found.
    """
    if not _CLASS_NAME.match(name):
        return [f"class name {name!r} must be lowercase snake_case"]
    if not isinstance(entry, dict):
        return [f"classes.{name} must be an object"]
    problems = []
    for key in _CLASS_NUMBERS:
        value = entry.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < (0 if key == "lods" else 1):
            problems.append(f"classes.{name}.{key} must be a {'non-negative' if key == 'lods' else 'positive'} integer")
    for key in _CLASS_FLAGS:
        if not isinstance(entry.get(key), bool):
            problems.append(f"classes.{name}.{key} must be true or false")
    texture = entry.get("texture_max")
    if isinstance(texture, int) and texture & (texture - 1):
        problems.append(f"classes.{name}.texture_max must be a power of two")
    ratios = entry.get("lod_ratios")
    if not isinstance(ratios, list) or len(ratios) != entry.get("lods"):
        problems.append(f"classes.{name}.lod_ratios must have one ratio per LOD level ({entry.get('lods')})")
    elif any(not _positive(r) or r >= 1 for r in ratios) or ratios != sorted(ratios, reverse=True):
        problems.append(f"classes.{name}.lod_ratios must be decreasing fractions between 0 and 1")
    height = entry.get("height_m")
    if not (isinstance(height, list) and len(height) == 2 and all(_positive(h) for h in height) and height[0] < height[1]):
        problems.append(f"classes.{name}.height_m must be [min, max] in meters")
    overlap = entry.get("uv_overlap_max")
    if not _non_negative(overlap) or overlap > 1:
        problems.append(f"classes.{name}.uv_overlap_max must be a fraction between 0 and 1")
    if entry.get("humanoid") and not entry.get("skinned"):
        problems.append(f"classes.{name}: a humanoid class must be skinned")
    return problems


def _positive(value: Any) -> bool:
    """bool: Whether ``value`` is a number > 0 (booleans excluded)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _non_negative(value: Any) -> bool:
    """bool: Whether ``value`` is a number >= 0 (booleans excluded)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0
