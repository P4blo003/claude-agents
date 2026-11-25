"""Create the workspace and new matters from the skill's templates."""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import re
from pathlib import Path
from typing import Optional

# Internal:
from ..atomic import create_exclusive, write_text_atomic
from ..deadlines.store import OPEN_STATUSES, DeadlineStore
from ..errors import WorkspaceError
from ..sources.normalize import fold
from ..workspace import MARKER_NAME, WORKSPACE_DIRNAME, Matter, Workspace




# ==============================
# CONSTANTS
# ==============================

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = PLUGIN_ROOT / "skills" / "lead-counsel" / "templates"
MATTER_TEMPLATES = ("MATTER.md", "matter.json", "DECISIONS.md")
FACTS_TEMPLATE = "FACTS.md"

# Folder of legal/ where matter numbers are reserved (one empty file per number).
NUMBERS_DIR = ".matter-numbers"
MAX_SLUG_WORDS_CHARS = 40
GITIGNORE = "# legal-agents: client documents and work product stay out of version control.\n*\n"




# ==============================
# FUNCTIONS
# ==============================

def slugify(text: str) -> str:
    """
    Turn a title into the words part of a matter slug.

    Args:
        text (str): The matter's title.

    Returns:
        str: Lowercase ASCII words joined by ``-`` (at most ``MAX_SLUG_WORDS_CHARS`` characters).

    Raises:
        WorkspaceError: The title has no letters or digits.
    """
    words = re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")
    words = words[:MAX_SLUG_WORDS_CHARS].rstrip("-")
    if not words:
        raise WorkspaceError("the matter title needs at least one letter or digit")
    return words


def _template(name: str) -> str:
    """
    Read a template of the lead-counsel skill.

    Args:
        name (str): Template file name.

    Returns:
        str: Its content.

    Raises:
        WorkspaceError: The template is missing from the plugin.
    """
    path = TEMPLATES / name
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise WorkspaceError(f"plugin template missing: {path}") from None


def init_workspace(project_root: Path) -> tuple[Workspace, list[str]]:
    """
    Create ``legal/`` with its marker, ``.gitignore`` and index. Idempotent.

    Args:
        project_root (Path): The project folder.

    Returns:
        tuple[Workspace, list[str]]: The workspace and the files created (empty if it already existed).
    """
    workspace = Workspace(project_root.resolve())
    created: list[str] = []
    workspace.legal_dir.mkdir(parents=True, exist_ok=True)
    for name, content in ((MARKER_NAME, _template("workspace.json")), (".gitignore", GITIGNORE)):
        path = workspace.legal_dir / name
        if not path.exists():
            write_text_atomic(path, content)
            created.append(f"{WORKSPACE_DIRNAME}/{name}")
    if not workspace.index_md.exists():
        write_index(workspace)
        created.append(f"{WORKSPACE_DIRNAME}/INDEX.md")
    return workspace, created


def new_matter(workspace: Workspace, title: str, year: Optional[int] = None, today: Optional[dt.date] = None) -> Matter:
    """
    Create a matter folder from the templates.

    The number is reserved atomically, so two matters created at the same time
    never get the same ``<year>-<NNN>``.

    Args:
        workspace (Workspace): The workspace.
        title (str): The matter's title.
        year (Optional[int]): Year of the slug (default: the current year).
        today (Optional[dt.date]): The current date (default: the system date).

    Returns:
        Matter: The new matter, ``legal/<year>-<NNN>-<slug>/``.

    Raises:
        WorkspaceError: The title has no letters or digits, or a template is missing.
    """
    today = today or dt.date.today()
    year = year or today.year
    words = slugify(title)
    numbers = workspace.legal_dir / NUMBERS_DIR
    numbers.mkdir(parents=True, exist_ok=True)
    used = [int(m.slug[5:8]) for m in workspace.matters() if m.slug.startswith(f"{year}-")]
    used += [int(p.name[5:8]) for p in numbers.glob(f"{year}-*") if p.name[5:8].isdigit()]
    number = max(used, default=0) + 1
    while True:
        try:
            create_exclusive(numbers / f"{year}-{number:03d}", words.encode("utf-8"))
            break
        except FileExistsError:
            number += 1
    matter = Matter(workspace.legal_dir / f"{year}-{number:03d}-{words}")
    matter.path.mkdir(parents=True, exist_ok=False)
    for folder in Matter.SUBFOLDERS:
        (matter.path / folder).mkdir(parents=True, exist_ok=True)
    values = {"{{slug}}": matter.slug, "{{title}}": title.strip(), "{{date}}": today.isoformat()}
    for name in MATTER_TEMPLATES:
        content = _template(name)
        for key, value in values.items():
            # Inside JSON templates the value must stay a valid JSON string.
            content = content.replace(key, value.replace('"', '\\"') if name.endswith(".json") else value)
        write_text_atomic(matter.path / name, content)
    write_text_atomic(matter.facts_md, _template(FACTS_TEMPLATE).replace("{{slug}}", matter.slug))
    write_index(workspace)
    return matter


def write_index(workspace: Workspace) -> None:
    """
    Regenerate ``legal/INDEX.md``: every matter with its status and next deadline.

    Args:
        workspace (Workspace): The workspace.
    """
    lines = [
        "# Asuntos",
        "",
        "> Generado por `legal-matter index`. No lo edites a mano.",
        "",
        "| Asunto | Título | Estado | Área | Próximo plazo |",
        "|---|---|---|---|---|",
    ]
    for matter in workspace.matters():
        try:
            settings = matter.settings()
            title, status, area = settings.title, settings.status, settings.area
        except WorkspaceError:
            title, status, area = "(matter.json ilegible)", "?", ""
        records, _ = DeadlineStore(matter).all_lenient()
        open_dates = sorted(
            (r.get("binding") or {}).get("last_moment_date", "")
            for r in records if r.get("status") in OPEN_STATUSES
        )
        next_deadline = next((d for d in open_dates if d), "—")
        cells = [matter.slug, title or "—", status or "—", area or "—", next_deadline]
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    if not workspace.matters():
        lines.append("| — | Sin asuntos | — | — | — |")
    write_text_atomic(workspace.index_md, "\n".join(lines) + "\n")
