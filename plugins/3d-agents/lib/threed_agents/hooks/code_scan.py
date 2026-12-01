"""Static scan of the Python sent to Blender through ``execute_blender_code``.

The scan reads the code's syntax tree (it never runs it) and objects to:

* modules that reach the network, start processes or move/delete files
  (``subprocess``, ``socket``, ``urllib``, ``shutil``, ``pathlib``...), and the
  dangerous ``os`` functions (``remove``, ``rename``, ``system``...);
* dynamic code that would hide from the scan (``exec``, ``eval``, ``__import__``,
  ``getattr`` on modules, ``bpy.app.handlers``/``timers``, ``text.run_script``);
* Blender operators that wipe the session or change the user's setup
  (factory settings, quit, preferences, add-ons, extensions, scripts);
* saving a ``.blend`` anywhere but a *new* version in an asset's ``work/`` (or ``kits/``),
  and writing exports, bakes or images outside the asset's ``work/`` and ``textures/``
  (``export/`` belongs to ``art-export``, which audits before writing);
* opening another file without first checking ``bpy.data.is_dirty`` (unsaved user work);
* absolute paths outside the project (the plugin's own ``lib`` is allowed).

It is a safety net against mistakes, not a sandbox: Python can always be
obfuscated further. Paths it cannot work out (not built from literals) are
refused for writes, so agents write them as literals or simple joins.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import ast
import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional




# ==============================
# CONSTANTS
# ==============================

FORBIDDEN_MODULES = frozenset({
    "subprocess", "socket", "socketserver", "urllib", "urllib3", "http", "requests", "httpx", "aiohttp",
    "ftplib", "smtplib", "telnetlib", "ssl", "ctypes", "multiprocessing", "webbrowser", "shutil", "pathlib",
    "asyncio", "pty", "paramiko", "tempfile", "xmlrpc", "imaplib", "poplib", "nntplib",
})
OS_FORBIDDEN = frozenset({
    "remove", "unlink", "rmdir", "removedirs", "rename", "renames", "replace", "system", "popen", "startfile",
    "kill", "killpg", "chmod", "chown", "lchown", "symlink", "link", "truncate", "fork", "forkpty",
    "putenv", "unsetenv", "chdir", "fchmod", "fchown", "posix_spawn", "posix_spawnp",
})
OS_FORBIDDEN_PREFIXES = ("exec", "spawn")
BUILTINS_FORBIDDEN = frozenset({"exec", "eval", "compile", "__import__", "breakpoint", "input"})
WM_FORBIDDEN = frozenset({
    "read_factory_settings", "read_homefile", "read_userpref", "read_factory_userpref", "quit_blender",
    "save_userpref", "save_homefile", "url_open", "url_open_preset", "recover_last_session",
    "recover_auto_save", "revert_mainfile",
})
OPS_FORBIDDEN_AREAS = ("bpy.ops.preferences.", "bpy.ops.script.", "bpy.ops.extensions.", "bpy.ops.text.run_script")
DEFERRED_CODE = ("bpy.app.handlers", "bpy.app.timers", "bpy.app.driver_namespace")
_MODULE_HEADS = frozenset({"os", "sys", "builtins", "importlib", "bpy", "bpy.ops", "bpy.app"})

BLEND_SAVES = frozenset({"save_mainfile", "save_as_mainfile", "save_copy"})
# Read operations whose path argument must stay inside the project.
_READ_CALL = re.compile(r"^bpy\.ops\.(import_scene|import_mesh|import_anim|import_curve)\.|^bpy\.ops\.wm\.(\w+_import|append|link|open_mainfile)$|\.(images|libraries|sounds|fonts)\.load$")
# Write operations whose path argument must be an allowed target.
_WRITE_CALL = re.compile(r"^bpy\.ops\.export_\w+\.|^bpy\.ops\.wm\.\w+_export$|^bpy\.ops\.object\.bake(_image)?$|\.save_render$")

# Asset subfolders where agent code may write. export/ is written only by the plugin's
# exporter (`art-export`), which audits first; nobody exports around the audit.
WRITE_FOLDERS = ("work", "textures")

_ABS_PATH = re.compile(r"^(~[/\\]|/[^/]|[A-Za-z]:[\\/])")
_WRITE_MODE = re.compile(r"[wax+]")
_ASSET_DIR = re.compile(r"^AST-\d{3,}-[a-z0-9-]+$")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class ScanContext:
    """
    Where the code may read and write.

    Attributes:
        project_dir (Path): The project folder (resolved).
        plugin_lib (Path): The plugin's ``lib`` folder (snippets import from it).
    """

    project_dir: Path
    plugin_lib: Path

    @property
    def art_dir(self) -> Path:
        """Path: ``art/``."""
        return self.project_dir / "art"


class _Scanner(ast.NodeVisitor):
    """
    Walks the syntax tree and collects problems.
    """

    def __init__(self, ctx: ScanContext, constants: dict[str, str], aliases: dict[str, str], source: str) -> None:
        """
        Args:
            ctx (ScanContext): Allowed locations.
            constants (dict[str, str]): Names bound once to a string the scan could work out.
            aliases (dict[str, str]): Local name → dotted module/function it was imported as.
            source (str): The code (for textual checks).
        """
        self.ctx = ctx
        self.constants = constants
        self.aliases = aliases
        self.source = source
        self.problems: list[str] = []

    # -- helpers -------------------------------------------------------------------
    def problem(self, node: ast.AST, text: str) -> None:
        """
        Record a problem with its line.

        Args:
            node (ast.AST): Where.
            text (str): What.
        """
        line = getattr(node, "lineno", "?")
        entry = f"línea {line}: {text}"
        if entry not in self.problems:
            self.problems.append(entry)

    def dotted(self, node: ast.AST) -> str:
        """
        Dotted name of an expression, with imports resolved (``o.remove`` → ``os.remove``).

        Args:
            node (ast.AST): A Name/Attribute/Call/Subscript chain.

        Returns:
            str: e.g. ``bpy.ops.wm.save_as_mainfile`` or ``?.save_render`` for unknown bases.
        """
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            return f"{self.dotted(node.value)}.{node.attr}"
        if isinstance(node, ast.Call):
            return self.dotted(node.func) + "()"
        if isinstance(node, ast.Subscript):
            return self.dotted(node.value) + "[]"
        return "?"

    def fold(self, node: Optional[ast.AST]) -> Optional[str]:
        """
        Work out a string built from literals.

        Supports literals, names bound once to such strings, f-strings, ``+`` and
        ``os.path.join``/``normpath``/``abspath``/``expanduser``.

        Args:
            node (Optional[ast.AST]): The expression.

        Returns:
            Optional[str]: The string, or None when it depends on runtime values.
        """
        if node is None:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return self.constants.get(node.id)
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append(str(value.value))
                elif isinstance(value, ast.FormattedValue) and value.format_spec is None:
                    folded = self.fold(value.value)
                    if folded is None:
                        return None
                    parts.append(folded)
                else:
                    return None
            return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.fold(node.left), self.fold(node.right)
            return left + right if left is not None and right is not None else None
        if isinstance(node, ast.Call) and not node.keywords:
            name = self.dotted(node.func)
            args = [self.fold(a) for a in node.args]
            if any(a is None for a in args):
                return None
            if name == "os.path.join" and args:
                return os.path.join(*args)  # type: ignore[arg-type]
            if name in ("os.path.normpath", "os.path.abspath") and len(args) == 1:
                return os.path.normpath(args[0])  # type: ignore[arg-type]
            if name == "os.path.expanduser" and len(args) == 1:
                return os.path.expanduser(args[0])  # type: ignore[arg-type]
        return None

    def path_arg(self, call: ast.Call, keywords: tuple[str, ...] = ("filepath",), position: Optional[int] = 0) -> tuple[bool, Optional[str]]:
        """
        The path argument of a call.

        Args:
            call (ast.Call): The call.
            keywords (tuple[str, ...]): Keyword names that carry the path.
            position (Optional[int]): Positional index that carries it (None: keyword only).

        Returns:
            tuple[bool, Optional[str]]: (whether a path argument is present, its folded value).
        """
        for keyword in call.keywords:
            if keyword.arg in keywords:
                return True, self.fold(keyword.value)
        if position is not None and len(call.args) > position:
            return True, self.fold(call.args[position])
        return False, None

    def resolve(self, raw: str) -> Optional[Path]:
        """
        Absolute form of a path string.

        Args:
            raw (str): The path.

        Returns:
            Optional[Path]: The normalized absolute path, or None for relative paths (``//`` excluded).
        """
        expanded = os.path.expanduser(raw)
        if not os.path.isabs(expanded):
            return None
        return Path(os.path.realpath(expanded))

    def inside(self, path: Path, root: Path) -> bool:
        """
        Whether a path is a root or inside it (case-insensitive, like macOS).

        Args:
            path (Path): Resolved path.
            root (Path): Resolved root.

        Returns:
            bool: True when inside.
        """
        a = [p.casefold() for p in path.parts]
        b = [p.casefold() for p in Path(os.path.realpath(root)).parts]
        return a[: len(b)] == b

    def asset_part(self, path: Path) -> Optional[tuple[str, str]]:
        """
        Place a path inside ``art/assets/``.

        Args:
            path (Path): Resolved path.

        Returns:
            Optional[tuple[str, str]]: (asset folder, first subfolder) or None.
        """
        assets = Path(os.path.realpath(self.ctx.art_dir / "assets"))
        if not self.inside(path, assets):
            return None
        rest = path.parts[len(assets.parts):]
        if len(rest) < 3 or not _ASSET_DIR.match(rest[0]):
            return None
        return rest[0], rest[1]

    def check_write(self, node: ast.AST, raw: Optional[str], what: str, blend: bool = False) -> None:
        """
        Judge a write target.

        Args:
            node (ast.AST): The call or assignment.
            raw (Optional[str]): The folded path (None when it could not be worked out).
            what (str): Description for the message.
            blend (bool): Whether it saves a ``.blend`` (must be a new version in work/ or kits/).
        """
        if raw is None:
            self.problem(node, f"{what}: la ruta no se puede verificar (escríbela como literal o os.path.join de literales)")
            return
        if raw.startswith("//"):
            relative = posixpath.normpath(raw[2:].replace("\\", "/"))
            if blend or relative.startswith("../..") or relative.startswith("/"):
                self.problem(node, f"{what}: ruta relativa al .blend no permitida aquí ({raw}); usa una ruta absoluta del asset")
            return
        path = self.resolve(raw)
        if path is None:
            self.problem(node, f"{what}: ruta relativa ({raw}); usa una ruta absoluta dentro de art/")
            return
        kits = Path(os.path.realpath(self.ctx.art_dir / "kits"))
        place = self.asset_part(path)
        if blend:
            if path.suffix.lower() != ".blend":
                self.problem(node, f"{what}: debe guardar un .blend")
            elif not ((place and place[1] == "work") or self.inside(path, kits)):
                self.problem(node, f"{what}: los .blend se guardan solo en art/assets/<asset>/work/ o art/kits/ ({raw})")
            elif path.exists():
                self.problem(node, f"{what}: {path.name} ya existe; guarda una versión nueva (`art-asset next-version <asset>`)")
            return
        if not ((place and place[1] in WRITE_FOLDERS) or self.inside(path, kits)):
            hint = " (export/ lo escribe solo `art-export`, que audita antes)" if place and place[1] == "export" else ""
            self.problem(node, f"{what}: solo se escribe en work/ o textures/ de un asset, o en art/kits/ ({raw}){hint}")

    def check_read(self, node: ast.AST, raw: Optional[str], what: str) -> None:
        """
        Judge a read source: it must be inside the project (originals are imported with `art-asset import`).

        Args:
            node (ast.AST): The call.
            raw (Optional[str]): The folded path (unknown paths are allowed for reads).
            what (str): Description for the message.
        """
        if raw is None or raw.startswith("//"):
            return
        path = self.resolve(raw)
        if path is not None and not self.inside(path, self.ctx.project_dir):
            self.problem(node, f"{what}: lee fuera del proyecto ({raw}); importa primero el fichero con `art-asset import`")

    # -- visitors ------------------------------------------------------------------
    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.check_module(node, alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        self.check_module(node, module)
        if module == "os":
            for alias in node.names:
                self.check_os(node, alias.name)
        if module in ("bpy.ops.wm",):
            for alias in node.names:
                if alias.name in WM_FORBIDDEN:
                    self.problem(node, f"bpy.ops.wm.{alias.name} no está permitido")
        for alias in node.names:
            full = f"{module}.{alias.name}"
            if any(full.startswith(p.rstrip(".")) for p in DEFERRED_CODE + OPS_FORBIDDEN_AREAS):
                self.problem(node, f"{full} no está permitido")
        self.generic_visit(node)

    def check_module(self, node: ast.AST, module: str) -> None:
        """
        Object to forbidden modules.

        Args:
            node (ast.AST): The import.
            module (str): Dotted module name.
        """
        if module.split(".")[0] in FORBIDDEN_MODULES:
            self.problem(node, f"el módulo {module} no está permitido (red, procesos o ficheros fuera de Blender)")

    def check_os(self, node: ast.AST, name: str) -> None:
        """
        Object to dangerous ``os`` functions.

        Args:
            node (ast.AST): Where.
            name (str): Function name.
        """
        if name in OS_FORBIDDEN or name.startswith(OS_FORBIDDEN_PREFIXES):
            self.problem(node, f"os.{name} no está permitido (borra, mueve o ejecuta fuera de Blender)")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        full = self.dotted(node)
        deferred = next((p for p in DEFERRED_CODE if full.startswith(p)), None)
        if deferred:
            self.problem(node, f"{deferred}: código diferido que escaparía a la revisión")
        if full.startswith("os.") and full.count(".") == 1:
            self.check_os(node, node.attr)
        if ".preferences" in full and full.startswith(("bpy.context", "C.", "context")):
            self.problem(node, "no se tocan las preferencias de Blender del usuario")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = self.dotted(node.func)
        short = name.rsplit(".", 1)[-1]
        if name in BUILTINS_FORBIDDEN:
            self.problem(node, f"{name}() no está permitido (código dinámico)")
        if name in ("getattr", "setattr", "delattr") and node.args and self.dotted(node.args[0]) in _MODULE_HEADS:
            self.problem(node, f"{name}() sobre un módulo no está permitido")
        if name == "importlib.import_module":
            module = self.fold(node.args[0]) if node.args else None
            if module is None:
                self.problem(node, "importlib.import_module con nombre no literal")
            else:
                self.check_module(node, module)
        if name.startswith(OPS_FORBIDDEN_AREAS):
            self.problem(node, f"{name} no está permitido (preferencias, extensiones o scripts)")
        if name.startswith("bpy.ops.wm.") and short in WM_FORBIDDEN:
            self.problem(node, f"{name} no está permitido (borra la sesión o cambia la configuración del usuario)")
        if name.startswith("bpy.ops.wm.") and short in BLEND_SAVES:
            present, raw = self.path_arg(node, position=None)
            if not present:
                self.problem(node, f"{name} sin filepath sobrescribe el fichero abierto; usa save_as_mainfile con la ruta de `art-asset next-version`")
            else:
                self.check_write(node, raw, name, blend=True)
        elif _WRITE_CALL.search(name):
            present, raw = self.path_arg(node, position=0 if short == "save_render" else None)
            if present:
                self.check_write(node, raw, name)
            elif short != "bake":
                self.problem(node, f"{name} sin filepath: indica la ruta de destino")
        elif _READ_CALL.search(name):
            present, raw = self.path_arg(node, keywords=("filepath", "directory"), position=0 if name.endswith(".load") else None)
            self.check_read(node, raw if present else None, name)
            if short == "open_mainfile" and "is_dirty" not in self.source:
                self.problem(node, "open_mainfile descarta cambios sin guardar: comprueba antes bpy.data.is_dirty y, si es True, para y avisa")
        if name == "open" or name.endswith("io.open"):
            mode = None
            for keyword in node.keywords:
                if keyword.arg == "mode":
                    mode = self.fold(keyword.value)
            if mode is None and len(node.args) > 1:
                mode = self.fold(node.args[1])
            if mode is None and (len(node.args) > 1 or any(k.arg == "mode" for k in node.keywords)):
                self.problem(node, "open() con modo no literal")
            elif mode and _WRITE_MODE.search(mode):
                present, raw = self.path_arg(node, keywords=("file",), position=0)
                self.check_write(node, raw, "open() para escribir")
        if short == "unlink" and not node.args and not node.keywords:
            self.problem(node, ".unlink() borra ficheros")
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Attribute) and target.attr in ("filepath", "filepath_raw"):
                self.check_write(node, self.fold(node.value), f"asignar {target.attr}")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        value = node.value
        if isinstance(value, str) and "\n" not in value and _ABS_PATH.match(value):
            path = self.resolve(value)
            if path is not None and not (self.inside(path, self.ctx.project_dir) or self.inside(path, self.ctx.plugin_lib)):
                self.problem(node, f"ruta fuera del proyecto: {value}")




# ==============================
# FUNCTIONS
# ==============================

def _bindings(tree: ast.AST) -> tuple[dict[str, list[ast.AST]], dict[str, str]]:
    """
    Simple name bindings and import aliases.

    Args:
        tree (ast.AST): The module.

    Returns:
        tuple[dict[str, list[ast.AST]], dict[str, str]]: Values assigned to each plain name, and
        local name → imported dotted name.
    """
    values: dict[str, list[ast.AST]] = {}
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values.setdefault(target.id, []).append(node.value)
                else:
                    for inner in ast.walk(target):
                        if isinstance(inner, ast.Name):
                            values.setdefault(inner.id, []).append(ast.Constant(value=None))
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and isinstance(node.target, ast.Name):
            values.setdefault(node.target.id, []).append(ast.Constant(value=None))
        elif isinstance(node, (ast.For, ast.comprehension)):
            for inner in ast.walk(node.target):
                if isinstance(inner, ast.Name):
                    values.setdefault(inner.id, []).append(ast.Constant(value=None))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return values, aliases


def scan(code: str, ctx: ScanContext) -> list[str]:
    """
    Scan Blender code.

    Args:
        code (str): The Python source sent to ``execute_blender_code``.
        ctx (ScanContext): Allowed locations.

    Returns:
        list[str]: Problems found (empty when the code may run).
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"el código no se puede analizar ({exc.msg}, línea {exc.lineno})"]
    values, aliases = _bindings(tree)
    constants: dict[str, str] = {}
    scanner = _Scanner(ctx, constants, aliases, code)
    # Names bound exactly once; resolve in a few rounds so later names can use earlier ones.
    single = {name: nodes[0] for name, nodes in values.items() if len(nodes) == 1}
    for _ in range(4):
        for name, node in single.items():
            if name not in constants:
                folded = scanner.fold(node)
                if folded is not None:
                    constants[name] = folded
    scanner.visit(tree)
    return scanner.problems
