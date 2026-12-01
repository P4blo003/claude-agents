"""Audit rules: Blender statistics + pipeline + asset metadata → findings.

Every rule has a minimum stage. From that stage of the asset on, its findings
have their full severity; before it they are warnings (the budget is visible
early but does not block a blockout). Rules about things that do not exist yet
at an early stage (UVs, LODs, textures, weights, clips) are skipped until then.

Severities: ``error`` blocks the gate and the export; ``warning`` needs a written
justification in the brief; ``info`` is context.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

# Internal:
from ..errors import StatsError
from ..pipeline.model import Pipeline
from ..workspace import STAGES




# ==============================
# CONSTANTS
# ==============================

STATS_FORMAT = 1
SEVERITIES = ("error", "warning", "info")

LOD_SUFFIX = re.compile(r"_LOD(\d+)$", re.IGNORECASE)
COLLIDER_SUFFIX = re.compile(r"_Collider(_\d+)?$")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class Finding:
    """
    One problem found by the audit.

    Attributes:
        rule (str): Rule id, e.g. ``mesh.ngons``.
        severity (str): ``error``, ``warning`` or ``info``.
        target (str): Object, material, image or action concerned (``asset`` for totals).
        message (str): What is wrong (Spanish).
        fix (str): How to fix it (Spanish).
        value (Any): Measured value.
        limit (Any): Allowed value.
    """

    rule: str
    severity: str
    target: str
    message: str
    fix: str = ""
    value: Any = None
    limit: Any = None

    def render(self) -> str:
        """str: One line for terminal summaries."""
        mark = {"error": "✘", "warning": "▲", "info": "·"}[self.severity]
        fix = f" → {self.fix}" if self.fix else ""
        return f"{mark} [{self.rule}] {self.target}: {self.message}{fix}"


@dataclass
class AuditResult:
    """
    The outcome of an audit.

    Attributes:
        findings (list[Finding]): Every finding, errors first.
        totals (dict[str, Any]): Asset-level figures (triangles per LOD, materials, size...).
        stage (str): Stage the audit was judged at.
    """

    findings: list[Finding] = field(default_factory=list)
    totals: dict[str, Any] = field(default_factory=dict)
    stage: str = "brief"

    @property
    def errors(self) -> list[Finding]:
        """list[Finding]: The errors."""
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        """list[Finding]: The warnings."""
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def passed(self) -> bool:
        """bool: True when there are no errors."""
        return not self.errors

    def extend(self, findings: list[Finding]) -> None:
        """
        Add findings and keep them sorted (errors first).

        Args:
            findings (list[Finding]): Extra findings.
        """
        self.findings = sort_findings(self.findings + findings)

    def to_dict(self) -> dict[str, Any]:
        """dict[str, Any]: JSON-ready form."""
        return {
            "stage": self.stage,
            "passed": self.passed,
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "totals": self.totals,
            "findings": [asdict(f) for f in self.findings],
        }


class _Auditor:
    """
    Applies the rules to one statistics file.
    """

    def __init__(self, stats: dict[str, Any], pipeline: Pipeline, meta: dict[str, Any], stage: str) -> None:
        """
        Args:
            stats (dict[str, Any]): Output of ``blender/collect.py``.
            pipeline (Pipeline): The pipeline.
            meta (dict[str, Any]): The asset's ``asset.json``.
            stage (str): Stage to judge at.
        """
        self.stats = stats
        self.pipeline = pipeline
        self.meta = meta
        self.stage = stage
        self.budget = pipeline.asset_class(str(meta.get("class")))
        self.skinned = bool(meta.get("skinned", self.budget["skinned"]))
        self.humanoid = bool(meta.get("humanoid", self.budget["humanoid"])) and self.skinned
        self.findings: list[Finding] = []
        self.objects = stats.get("objects", [])
        self.render_meshes = [o for o in self.objects if _kind(o) == "mesh"]
        self.colliders = [o for o in self.objects if _kind(o) == "collider"]
        self.armatures = [o for o in self.objects if _kind(o) == "armature"]

    # -- helpers -------------------------------------------------------------------
    def reached(self, stage: str) -> bool:
        """
        Whether the asset is at or past a stage.

        Args:
            stage (str): A stage.

        Returns:
            bool: True from that stage on.
        """
        return STAGES.index(self.stage) >= STAGES.index(stage)

    def add(self, rule: str, from_stage: str, severity: str, target: str, message: str, fix: str = "",
            value: Any = None, limit: Any = None) -> None:
        """
        Record a finding, downgraded to a warning before its stage.

        Args:
            rule (str): Rule id.
            from_stage (str): Stage from which the full severity applies.
            severity (str): Full severity.
            target (str): What it concerns.
            message (str): What is wrong.
            fix (str): How to fix it.
            value (Any): Measured value.
            limit (Any): Allowed value.
        """
        if severity == "error" and not self.reached(from_stage):
            severity = "warning"
        self.findings.append(Finding(rule, severity, target, message, fix, value, limit))

    def naming(self, kind: str, name: str) -> bool:
        """
        Whether a name follows the pipeline's convention.

        Args:
            kind (str): Key of ``naming`` (``mesh``, ``material``...).
            name (str): The name.

        Returns:
            bool: True when it matches the whole regex.
        """
        return re.fullmatch(self.pipeline.data["naming"][kind], name) is not None

    # -- rules ---------------------------------------------------------------------
    def run(self) -> AuditResult:
        """
        Apply every rule.

        Returns:
            AuditResult: The findings, errors first, and the totals.
        """
        self.scene_rules()
        if not self.stats.get("export_collection_found") or not self.objects:
            what = "no existe" if not self.stats.get("export_collection_found") else "está vacía"
            self.add("export.collection", "brief", "error", "asset",
                     f"la colección de exportación «{self.stats.get('export_collection')}» {what}",
                     "mete en ella solo lo que va a Unity (mallas, LODs, colliders, armature, sockets)")
            return self._result({})
        for obj in self.objects:
            self.object_rules(obj)
        totals = self.budget_rules()
        if self.reached("surfacing"):
            self.material_rules()
        if self.skinned and self.reached("rig"):
            self.rig_rules()
        if self.stats.get("actions") and (self.reached("animation") or not self.skinned):
            self.animation_rules()
        return self._result(totals)

    def _result(self, totals: dict[str, Any]) -> AuditResult:
        """
        Sort the findings into a result.

        Args:
            totals (dict[str, Any]): Asset-level figures.

        Returns:
            AuditResult: The result.
        """
        return AuditResult(sort_findings(self.findings), totals, self.stage)

    def scene_rules(self) -> None:
        """Scene units and frame rate."""
        scene = self.stats.get("scene", {})
        units = self.pipeline.data["units"]
        if scene.get("unit_system") != units["system"] or abs(float(scene.get("scale_length", 0)) - float(units["scale_length"])) > 1e-6:
            self.add("scene.units", "brief", "error", "escena",
                     f"unidades {scene.get('unit_system')} con escala {scene.get('scale_length')}",
                     f"Scene Properties → Units: {units['system']}, Unit Scale {units['scale_length']} (1 unidad = 1 m)",
                     scene.get("scale_length"), units["scale_length"])
        if self.stats.get("file", {}).get("dirty"):
            self.add("scene.unsaved", "brief", "warning", "escena",
                     "la escena tiene cambios sin guardar: esta auditoría no corresponde a ningún fichero de trabajo",
                     "guarda una versión nueva en work/ y vuelve a auditar")

    def object_rules(self, obj: dict[str, Any]) -> None:
        """
        Rules for one exported object.

        Args:
            obj (dict[str, Any]): Its statistics.
        """
        name, kind = obj["name"], _kind(obj)
        if not obj.get("exportable_type", True):
            self.add("export.object_type", "brief", "error", name, f"objeto de tipo {obj['type']} en la colección de exportación",
                     "sácalo de la colección o conviértelo en malla")
            return
        naming_key = {"mesh": "mesh", "collider": "collider", "armature": "armature", "empty": "empty"}[kind]
        if not self.naming(naming_key, name):
            self.add("naming.object", "mesh", "error", name, f"el nombre no sigue la convención de {naming_key}",
                     f"renómbralo según naming.{naming_key} de pipeline.json", name, self.pipeline.data["naming"][naming_key])
        self.transform_rules(obj)
        if obj.get("mesh"):
            self.mesh_rules(obj, kind)

    def transform_rules(self, obj: dict[str, Any]) -> None:
        """
        Transforms must be applied (rotation 0, scale 1); the root pivot sits at the origin.

        Args:
            obj (dict[str, Any]): Object statistics.
        """
        tol = float(self.pipeline.data["geometry"]["transform_tolerance"])
        name = obj["name"]
        scale = obj.get("scale", [1, 1, 1])
        if any(abs(s - 1.0) > tol for s in scale):
            self.add("transform.scale", "blockout", "error", name, f"escala sin aplicar {scale}",
                     "Ctrl+A → Scale (en armatures, antes de pesar)", scale, [1, 1, 1])
        if any(s < 0 for s in scale):
            self.add("transform.negative_scale", "brief", "error", name, "escala negativa: invierte normales en Unity",
                     "aplica la escala y recalcula normales (Shift+N)")
        if abs(float(obj.get("rotation_angle_deg", 0))) > max(tol, 1e-3):
            self.add("transform.rotation", "blockout", "error", name, f"rotación sin aplicar ({obj['rotation_angle_deg']}°)",
                     "Ctrl+A → Rotation", obj.get("rotation_angle_deg"), 0)
        if obj.get("parent") is None and _kind(obj) != "collider":
            location = obj.get("location", [0, 0, 0])
            if any(abs(v) > tol for v in location):
                self.add("transform.pivot", "mesh", "warning", name,
                         f"el objeto raíz no está en el origen {location}: el pivote en Unity quedará desplazado",
                         "coloca el pivote donde se apoya el asset (base centrada, grid del kit) y el objeto en (0,0,0)", location, [0, 0, 0])

    def mesh_rules(self, obj: dict[str, Any], kind: str) -> None:
        """
        Topology, UV and texel-density rules for one mesh.

        Args:
            obj (dict[str, Any]): Object statistics.
            kind (str): ``mesh`` or ``collider``.
        """
        name, mesh = obj["name"], obj["mesh"]
        geo = self.pipeline.data["geometry"]
        checks = (
            ("mesh.ngons", "ngons", not geo["allow_ngons"], "n-gons: triangulación impredecible en Unity y tangentes rotas",
             "disuélvelos en quads/tris o triangula a mano donde no deforma"),
            ("mesh.multi_face_edges", "multi_face_edges", True, "aristas con 3 o más caras (no-manifold)",
             "Select → All by Trait → Non Manifold y repara"),
            ("mesh.loose", "loose_verts", True, "vértices sueltos sin cara", "Mesh → Clean Up → Delete Loose"),
            ("mesh.loose_edges", "loose_edges", True, "aristas sueltas sin cara", "Mesh → Clean Up → Delete Loose"),
            ("mesh.duplicate_verts", "duplicate_verts", True, "vértices duplicados (sobran)",
             f"Merge by Distance ({geo['merge_distance_m']} m)"),
            ("mesh.degenerate", "degenerate_faces", True, "caras de área nula", "Mesh → Clean Up → Degenerate Dissolve"),
            ("mesh.interior_faces", "interior_faces", True, "caras interiores ocultas (geometría que nunca se ve)",
             "Select → All by Trait → Interior Faces y bórralas"),
            ("mesh.inconsistent_normals", "inconsistent_normals_edges", True, "normales invertidas respecto a sus vecinas",
             "Mesh → Normals → Recalculate Outside y revisa con Face Orientation"),
        )
        for rule, key, enabled, message, fix in checks:
            count = int(mesh.get(key, 0))
            if enabled and count:
                self.add(rule, "mesh", "error", name, f"{count} {message}", fix, count, 0)
        if mesh.get("boundary_edges") and not geo["allow_boundary_edges"]:
            self.add("mesh.boundary_edges", "mesh", "error", name, f"{mesh['boundary_edges']} aristas abiertas", "cierra la malla", mesh["boundary_edges"], 0)
        if kind == "collider":
            if mesh.get("materials"):
                self.add("collider.materials", "mesh", "warning", name, "el collider tiene materiales", "quítale los materiales: no se renderiza")
            return
        self.uv_rules(name, mesh)

    def uv_rules(self, name: str, mesh: dict[str, Any]) -> None:
        """
        UV layers, overlap, bounds and texel density of a render mesh.

        Args:
            name (str): Object name.
            mesh (dict[str, Any]): Mesh statistics.
        """
        if not self.reached("surfacing"):
            return
        layers = mesh.get("uv_layers", [])
        if not layers:
            self.add("uv.missing", "surfacing", "error", name, "sin UVs", "desenvuelve la malla (UV0)")
            return
        uv0 = layers[0]
        if uv0.get("overlap", 0) > float(self.budget["uv_overlap_max"]):
            self.add("uv.overlap", "surfacing", "warning", name,
                     f"{uv0['overlap']:.1%} del UV0 se solapa (máx. {self.budget['uv_overlap_max']:.0%})",
                     "si es simetría/tiling intencionado, justifícalo en el brief; si no, separa las islas (el bake lo necesita)",
                     uv0["overlap"], self.budget["uv_overlap_max"])
        if uv0.get("out_of_bounds_faces") and not self.budget["tiling"]:
            self.add("uv.out_of_bounds", "surfacing", "error", name, f"{uv0['out_of_bounds_faces']} caras fuera del espacio 0–1",
                     "empaqueta las islas dentro de 0–1 (esta clase no usa tiling)", uv0["out_of_bounds_faces"], 0)
        if self.budget["uv2"]:
            if len(layers) < 2:
                self.add("uv.lightmap_missing", "surfacing", "error", name, "falta el UV2 de lightmap (clase estática)",
                         "crea un segundo canal UV sin solapes con margen (Lightmap Pack o desenvuelto a mano)")
            else:
                uv2 = layers[1]
                if uv2.get("overlap", 0) > 0.001 or uv2.get("out_of_bounds_faces"):
                    self.add("uv.lightmap_invalid", "surfacing", "error", name,
                             f"el UV2 de lightmap se solapa ({uv2.get('overlap', 0):.1%}) o sale de 0–1",
                             "el UV2 no admite solapes ni tiling: reempaquétalo", uv2.get("overlap"), 0)
        self.texel_rule(name, mesh, uv0)

    def texel_rule(self, name: str, mesh: dict[str, Any], uv0: dict[str, Any]) -> None:
        """
        Texel density against the class target, and its uniformity.

        Args:
            name (str): Object name.
            mesh (dict[str, Any]): Mesh statistics.
            uv0 (dict[str, Any]): Statistics of the first UV layer.
        """
        ratio = uv0.get("texel_ratio")
        if not ratio:
            return
        texture = self._texture_size(mesh.get("materials", [])) or int(self.budget["texture_max"])
        density = ratio * texture
        target = float(self.budget["texel_density_px_m"])
        texel = self.pipeline.data["texel"]
        deviation = abs(density - target) / target
        if deviation > float(texel["tolerance"]):
            self.add("texel.density", "surfacing", "warning", name,
                     f"densidad de texel {density:.0f} px/m con textura de {texture}px (objetivo {target:.0f} ± {texel['tolerance']:.0%})",
                     "escala las islas (Texel Density) o justifica la diferencia (p. ej. partes que nunca se ven de cerca)",
                     round(density, 1), target)
        variation = uv0.get("texel_variation")
        if variation is not None and not self.budget["tiling"] and variation > float(texel["max_variation"]):
            self.add("texel.uniformity", "surfacing", "warning", name,
                     f"densidad de texel desigual entre caras (variación {variation:.0%})",
                     "iguala la escala de las islas; da más resolución solo a lo que se ve de cerca y justifícalo",
                     variation, texel["max_variation"])

    def _texture_size(self, materials: list[str]) -> Optional[int]:
        """
        Largest image width used by some materials.

        Args:
            materials (list[str]): Material names.

        Returns:
            Optional[int]: The width, or None without images.
        """
        sizes = [img["size"][0] for m in self.stats.get("materials", []) if m["name"] in materials for img in m.get("images", [])]
        sizes = [s for s in sizes if s]
        return max(sizes) if sizes else None

    def budget_rules(self) -> dict[str, Any]:
        """
        Triangle budget, LOD chain and size of the asset.

        Returns:
            dict[str, Any]: Totals.
        """
        lod_tris: dict[int, int] = {}
        for obj in self.render_meshes:
            match = LOD_SUFFIX.search(obj["name"])
            level = int(match.group(1)) if match else 0
            lod_tris[level] = lod_tris.get(level, 0) + int(obj["mesh"].get("tris", 0))
        base = lod_tris.get(0, 0)
        limit = int(self.budget["tris_max"])
        if base > limit:
            self.add("budget.tris", "mesh", "error", "asset", f"{base} triángulos en LOD0 (presupuesto {limit})",
                     "elimina loops que no aportan silueta ni deformación; pasa el detalle al normal map", base, limit)
        elif base > 0.9 * limit:
            self.add("budget.tris_margin", "mesh", "info", "asset", f"{base} triángulos: más del 90 % del presupuesto ({limit})")
        ratios = self.budget["lod_ratios"]
        tolerance = float(self.pipeline.data["geometry"]["lod_ratio_tolerance"])
        if self.reached("export"):
            missing = [i for i in range(1, int(self.budget["lods"]) + 1) if i not in lod_tris]
            if missing:
                self.add("lod.missing", "export", "error", "asset", f"faltan LODs: {', '.join(f'LOD{i}' for i in missing)}",
                         "genera la cadena de LODs (sufijos _LOD1, _LOD2...) con los ratios del pipeline")
        for level, tris in sorted(lod_tris.items()):
            if level == 0 or not base:
                continue
            if level > len(ratios):
                self.add("lod.extra", "export", "warning", f"LOD{level}", "nivel de LOD que el pipeline no pide")
                continue
            allowed = ratios[level - 1] * base * (1 + tolerance)
            if tris > allowed:
                self.add("lod.ratio", "export", "error", f"LOD{level}",
                         f"{tris} triángulos ({tris / base:.0%} de LOD0; máximo {ratios[level - 1]:.0%})",
                         "reduce más este LOD (Decimate Collapse + limpieza, o retopo manual)", tris, int(allowed))
        totals: dict[str, Any] = {
            "lod_tris": {f"LOD{k}": v for k, v in sorted(lod_tris.items())},
            "tris_budget": limit,
            "render_meshes": len(self.render_meshes),
            "colliders": len(self.colliders),
        }
        size = self._size()
        if size is not None:
            low, high = self.budget["height_m"]
            totals["size_m"] = round(size, 4)
            if not low <= size <= high:
                axis = "altura" if self.skinned else "dimensión mayor"
                self.add("scale.size", "blockout", "error", "asset", f"{axis} {size:.3f} m fuera de lo esperado para la clase ({low}–{high} m)",
                         f"comprueba la escala con la referencia de {self.pipeline.data['units']['reference_height_m']} m", round(size, 4), [low, high])
        return totals

    def _size(self) -> Optional[float]:
        """
        Height (skinned classes) or largest dimension of the LOD0 render meshes.

        Returns:
            Optional[float]: Meters, or None without meshes.
        """
        boxes = [o["mesh"] for o in self.render_meshes if not LOD_SUFFIX.search(o["name"]) or LOD_SUFFIX.search(o["name"]).group(1) == "0"]
        boxes = [b for b in boxes if b.get("bounds_min") and b.get("verts")]
        if not boxes:
            return None
        mins = [min(b["bounds_min"][i] for b in boxes) for i in range(3)]
        maxs = [max(b["bounds_max"][i] for b in boxes) for i in range(3)]
        extent = [maxs[i] - mins[i] for i in range(3)]
        return extent[2] if self.skinned else max(extent)

    def material_rules(self) -> None:
        """Material count, slots and textures (from the surfacing stage)."""
        materials = sorted({m for o in self.render_meshes for m in o["mesh"].get("materials", [])})
        limit = int(self.budget["materials_max"])
        if len(materials) > limit:
            self.add("budget.materials", "surfacing", "error", "asset", f"{len(materials)} materiales (máx. {limit}): cada uno es un draw call",
                     "combina en atlas/trim sheet o fusiona materiales", len(materials), limit)
        for obj in self.render_meshes:
            mesh = obj["mesh"]
            if not mesh.get("materials"):
                self.add("material.missing", "surfacing", "error", obj["name"], "sin material", "asigna su material M_*")
            if mesh.get("empty_slots"):
                self.add("material.empty_slot", "surfacing", "error", obj["name"], f"{mesh['empty_slots']} huecos de material vacíos", "borra los slots vacíos")
            if mesh.get("unused_slots"):
                self.add("material.unused_slot", "surfacing", "error", obj["name"], f"{mesh['unused_slots']} slots de material sin caras",
                         "Material → Remove Unused Slots")
        textures = self.pipeline.data["textures"]
        for material in self.stats.get("materials", []):
            if material["name"] not in materials:
                continue
            if not self.naming("material", material["name"]):
                self.add("naming.material", "surfacing", "error", material["name"], "el nombre no sigue la convención de materiales",
                         "renómbralo según naming.material", material["name"], self.pipeline.data["naming"]["material"])
            for image in material.get("images", []):
                self.texture_rules(material["name"], image, textures)

    def texture_rules(self, material: str, image: dict[str, Any], textures: dict[str, Any]) -> None:
        """
        Size, power of two, naming, color space and saved state of one texture.

        Args:
            material (str): Material using it.
            image (dict[str, Any]): Image statistics.
            textures (dict[str, Any]): The pipeline's textures section.
        """
        name = image["name"]
        stem = re.sub(r"\.(png|tga|jpg|jpeg|exr|tif|tiff|psd)$", "", name, flags=re.IGNORECASE)
        width, height = image.get("size", [0, 0])
        limit = int(self.budget["texture_max"])
        if max(width, height) > limit:
            self.add("texture.size", "surfacing", "error", name, f"{width}×{height} px (máx. {limit} para la clase)",
                     "reduce la resolución o justifica una excepción en el pipeline", max(width, height), limit)
        if textures.get("power_of_two") and any(d <= 0 or d & (d - 1) for d in (width, height)):
            self.add("texture.power_of_two", "surfacing", "error", name, f"{width}×{height} no es potencia de dos (mipmaps y compresión)",
                     "reescala a potencia de dos", [width, height])
        if not self.naming("texture", stem):
            self.add("naming.texture", "surfacing", "error", name, "el nombre no sigue la convención T_<Asset>_<Mapa>",
                     "renómbrala (BaseMap, MetallicSmoothness, Normal, Occlusion, Emission, Mask)", stem, self.pipeline.data["naming"]["texture"])
        colorspace = str(image.get("colorspace", ""))
        if any(stem.endswith(s) for s in textures.get("non_color_suffixes", [])) and colorspace not in ("Non-Color", "Raw", "Linear", "Linear Rec.709"):
            self.add("texture.colorspace", "surfacing", "error", name, f"mapa de datos en espacio {colorspace}",
                     "ponla en Non-Color (normal, metallic/smoothness, AO y máscaras son datos, no color)")
        if any(stem.endswith(s) for s in textures.get("color_suffixes", [])) and colorspace not in ("sRGB",):
            self.add("texture.colorspace", "surfacing", "error", name, f"mapa de color en espacio {colorspace}", "ponla en sRGB")
        if not image.get("saved") and not image.get("packed"):
            self.add("texture.unsaved", "surfacing", "error", name, "textura generada o modificada sin guardar en disco",
                     f"guárdala en textures/ como PNG (material {material})")

    def rig_rules(self) -> None:
        """Armature and skinning (skinned classes, from the rig stage)."""
        skin = self.pipeline.data["skinning"]
        if len(self.armatures) != 1:
            self.add("rig.armature_count", "rig", "error", "asset", f"{len(self.armatures)} armatures en la exportación (debe haber 1)",
                     "un único armature por personaje")
        for arm in self.armatures:
            info = arm.get("armature", {})
            if info.get("deform_bones", 0) > skin["max_bones"]:
                self.add("rig.bones", "rig", "error", arm["name"], f"{info['deform_bones']} huesos de deformación (máx. {skin['max_bones']})",
                         "desactiva Deform en huesos de control/ayuda; fusiona huesos de giro innecesarios", info["deform_bones"], skin["max_bones"])
            roots = info.get("deform_roots", [])
            if len(roots) != 1:
                self.add("rig.roots", "rig", "error", arm["name"], f"{len(roots)} raíces de deformación ({', '.join(roots) or 'ninguna'})",
                         "una sola jerarquía de deformación (Hips/Root como raíz)")
            if self.humanoid:
                missing = [b for b in skin["humanoid_bones"] if b not in info.get("deform_names", [])]
                if missing:
                    self.add("rig.humanoid", "rig", "error", arm["name"], f"faltan huesos Humanoid: {', '.join(missing)}",
                             "nombra los huesos de deformación como HumanBodyBones de Unity (Hips, Spine, Chest...)", missing)
            if info.get("leaf_end_bones"):
                self.add("rig.leaf_bones", "rig", "warning", arm["name"], f"{len(info['leaf_end_bones'])} huesos *_end",
                         "bórralos o quítales Deform (Unity no los necesita)")
        for obj in self.render_meshes:
            skin_stats = obj["mesh"].get("skin")
            if skin_stats is None:
                if self.armatures:
                    self.add("skin.unbound", "rig", "error", obj["name"], "malla sin modificador Armature", "emparéntala con pesos (Ctrl+P → With Automatic Weights y corrige)")
                continue
            if skin_stats["max_influences"] > skin["max_influences"]:
                self.add("skin.influences", "rig", "error", obj["name"],
                         f"hasta {skin_stats['max_influences']} huesos por vértice (máx. {skin['max_influences']})",
                         f"Weights → Limit Total ({skin['max_influences']}) y Normalize All", skin_stats["max_influences"], skin["max_influences"])
            if skin_stats.get("unnormalized"):
                self.add("skin.unnormalized", "rig", "error", obj["name"], f"{skin_stats['unnormalized']} vértices con pesos que no suman 1",
                         "Weights → Normalize All (Lock Active desactivado)", skin_stats["unnormalized"], 0)
            if skin_stats.get("unweighted"):
                self.add("skin.unweighted", "rig", "error", obj["name"], f"{skin_stats['unweighted']} vértices sin peso", "pinta o transfiere pesos", skin_stats["unweighted"], 0)
            if skin_stats.get("non_bone_groups"):
                self.add("skin.stray_groups", "rig", "warning", obj["name"],
                         f"grupos de vértices que no son huesos de deformación: {', '.join(skin_stats['non_bone_groups'][:8])}",
                         "bórralos si no se usan (máscaras de modificadores aplicados)")

    def animation_rules(self) -> None:
        """Clip names, frame rate and loops."""
        anim = self.pipeline.data["animation"]
        fps = float(self.stats.get("scene", {}).get("fps", 0))
        if abs(fps - float(anim["fps"])) > 1e-3:
            self.add("anim.fps", "animation", "error", "escena", f"{fps:g} fps (pipeline: {anim['fps']})",
                     "Output Properties → Frame Rate", fps, anim["fps"])
        loops = set(self.meta.get("loops") or [])
        names = set()
        for action in self.stats.get("actions", []):
            name = action["name"]
            names.add(name)
            if not action.get("fcurves"):
                self.add("anim.empty", "animation", "warning", name, "acción vacía", "bórrala")
                continue
            if not self.naming("action", name):
                self.add("naming.action", "animation", "error", name, "el nombre no sigue la convención Personaje_Accion_Variante",
                         "renómbrala (es el nombre del clip en Unity)", name, self.pipeline.data["naming"]["action"])
            start, end = action.get("frame_range", [0, 0])
            if start != int(start) or end != int(end):
                self.add("anim.subframe_range", "animation", "error", name, f"rango {start}–{end} no entero", "ajusta inicio y fin a fotogramas enteros")
            if name in loops and action.get("loop_delta", 0) > float(anim["loop_tolerance"]):
                self.add("anim.loop", "animation", "error", name,
                         f"el primer y el último fotograma no coinciden (diferencia {action['loop_delta']})",
                         "copia la pose del primer fotograma al último y revisa tangentes (Cycles modifier)", action["loop_delta"], anim["loop_tolerance"])
        for missing in sorted(loops - names):
            self.add("anim.loop_missing", "animation", "error", missing, "clip declarado como bucle que no existe",
                     "créalo o quítalo con `art-asset loops`")




# ==============================
# FUNCTIONS
# ==============================

def sort_findings(findings: list[Finding]) -> list[Finding]:
    """
    Order findings: errors, then warnings, then info; by rule and target within each.

    Args:
        findings (list[Finding]): Findings.

    Returns:
        list[Finding]: Sorted copy.
    """
    order = {s: i for i, s in enumerate(SEVERITIES)}
    return sorted(findings, key=lambda f: (order[f.severity], f.rule, f.target))


def _kind(obj: dict[str, Any]) -> str:
    """
    Role of an exported object.

    Args:
        obj (dict[str, Any]): Object statistics.

    Returns:
        str: ``mesh``, ``collider``, ``armature``, ``empty`` or ``other``.
    """
    if obj.get("type") == "MESH":
        return "collider" if COLLIDER_SUFFIX.search(obj["name"]) else "mesh"
    return {"ARMATURE": "armature", "EMPTY": "empty"}.get(obj.get("type", ""), "other")


def check_stats(stats: Any) -> dict[str, Any]:
    """
    Validate the shape of a statistics file.

    Args:
        stats (Any): Parsed JSON.

    Returns:
        dict[str, Any]: The same object.

    Raises:
        StatsError: Not a statistics file of a supported format.
    """
    if not isinstance(stats, dict) or stats.get("format") != STATS_FORMAT:
        raise StatsError(f"not a 3d-agents statistics file (format {STATS_FORMAT} expected)")
    for key in ("scene", "objects", "export_collection", "export_collection_found", "file"):
        if key not in stats:
            raise StatsError(f"statistics file without {key!r}")
    if not isinstance(stats["objects"], list):
        raise StatsError("'objects' must be a list")
    return stats


def evaluate(stats: dict[str, Any], pipeline: Pipeline, meta: dict[str, Any], stage: Optional[str] = None) -> AuditResult:
    """
    Audit statistics against the pipeline.

    Args:
        stats (dict[str, Any]): Output of ``blender/collect.py``.
        pipeline (Pipeline): The pipeline.
        meta (dict[str, Any]): The asset's ``asset.json``.
        stage (Optional[str]): Stage to judge at (default: the asset's stage).

    Returns:
        AuditResult: The findings and totals.

    Raises:
        StatsError: Malformed statistics.
        PipelineError: The asset's class is not in the pipeline.
        ValueError: Unknown stage.
    """
    check_stats(stats)
    stage = stage or str(meta.get("stage", "brief"))
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}")
    return _Auditor(stats, pipeline, meta, stage).run()
