"""Shared test helpers (imported by every test module).

Run the suite with:  python3 -I -m unittest discover -s plugins/3d-agents/tests -t plugins/3d-agents/tests
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

# ==============================
# CONSTANTS
# ==============================

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
LIB = PLUGIN_ROOT / "lib"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

# The package is not installed: make it importable before importing it.
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

# Internal (after the path setup above):
from threed_agents.assets.registry import init_workspace, new_asset  # noqa: E402
from threed_agents.pipeline.model import Pipeline  # noqa: E402
from threed_agents.workspace import Asset, Workspace  # noqa: E402




# ==============================
# CLASSES
# ==============================

class WorkspaceCase(unittest.TestCase):
    """
    A temporary project with an ``art/`` workspace (stylized-pc preset) and one weapon asset.

    Attributes:
        tmp (Path): The project folder.
        workspace (Workspace): Its workspace.
        asset (Asset): ``AST-001``, a weapon.
    """

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = Path(os.path.realpath(self._dir.name))
        self._env = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.tmp)
        self.workspace, _ = init_workspace(self.tmp, "stylized-pc")
        self.asset = new_asset(self.workspace, "Espada larga", "weapon")

    def tearDown(self) -> None:
        if self._env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = self._env
        # Imported originals are read-only: make them writable so the folder can be removed.
        for root, _, files in os.walk(self.tmp):
            for name in files:
                os.chmod(os.path.join(root, name), 0o644)
        self._dir.cleanup()

    @property
    def pipeline(self) -> Pipeline:
        """Pipeline: The workspace's pipeline."""
        return Pipeline.load(self.workspace.pipeline_file)

    def set_meta(self, **values: Any) -> None:
        """
        Change fields of the asset's ``asset.json``.

        Args:
            **values (Any): Fields to set.
        """
        meta = self.asset.meta()
        meta.update(values)
        self.asset.save_meta(meta)

    def touch_work(self, version: int = 1) -> Path:
        """
        Create an (empty) work file.

        Args:
            version (int): Version number.

        Returns:
            Path: The file.
        """
        path = self.asset.folder("work") / f"{self.asset.slug}_v{version:03d}.blend"
        path.write_bytes(b"BLENDER")
        return path

    def write_stats(self, stats: dict[str, Any], name: str = "stats-20261201T100000Z.json") -> Path:
        """
        Write a statistics file into the asset's reports/.

        Args:
            stats (dict[str, Any]): The statistics.
            name (str): File name.

        Returns:
            Path: The file.
        """
        path = self.asset.folder("reports") / name
        path.write_text(json.dumps(stats), encoding="utf-8")
        return path




# ==============================
# FUNCTIONS
# ==============================

def load_fixture(name: str) -> dict[str, Any]:
    """
    Load a JSON fixture (a fresh copy every time).

    Args:
        name (str): File name in ``fixtures/``.

    Returns:
        dict[str, Any]: The parsed JSON.
    """
    return copy.deepcopy(json.loads((FIXTURES / name).read_text(encoding="utf-8")))


def clean_weapon_stats(asset_id: str = "AST-001", work_file: str = "") -> dict[str, Any]:
    """
    Statistics of a clean, export-ready weapon (passes every rule at the export stage).

    Args:
        asset_id (str): Asset id recorded in the statistics.
        work_file (str): Path recorded as the source file.

    Returns:
        dict[str, Any]: The statistics.
    """
    stats = load_fixture("stats_weapon_clean.json")
    stats["asset_id"] = asset_id
    stats["file"]["path"] = work_file
    stats["file"]["name"] = os.path.basename(work_file)
    return stats


def obj(stats: dict[str, Any], name: str) -> dict[str, Any]:
    """
    One object of a statistics dict.

    Args:
        stats (dict[str, Any]): The statistics.
        name (str): Object name.

    Returns:
        dict[str, Any]: Its entry.
    """
    return next(o for o in stats["objects"] if o["name"] == name)


def rules_of(result: Any, severity: str = "error") -> set[str]:
    """
    Rule ids of a result's findings with one severity.

    Args:
        result (AuditResult): The audit result.
        severity (str): ``error``, ``warning`` or ``info``.

    Returns:
        set[str]: The rule ids.
    """
    return {f.rule for f in result.findings if f.severity == severity}
