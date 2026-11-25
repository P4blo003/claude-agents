"""Citation checker for memos and drafts.

Reference syntax (the agents' prompts use exactly this):

* ids go inside square brackets or source comments: ``[A-003]``, ``[A-003; H-012]``,
  ``<!-- src: A-003, H-012 -->``. Ids elsewhere in the text are ignored.
* a literal quote of an authority is written in «guillemets» (or “curly quotes”)
  immediately followed by its reference: ``«el plazo concluirá…» [A-003]``.
* a memo or draft that replaces an earlier one says so in its header:
  ``Replaces: MEMO-001.md``. Replaced files are not checked.

Errors: unknown or superseded ``A-`` ids, quotes not found in the snapshot,
authorities derogated or annulled at their ``as_of``, unknown ``H-``/``D-``/``P-``/``DOC-`` ids.
Warnings: stale checks, newer or pending versions, outdated consolidation,
unreachable sources, and legal references without any ``A-`` id.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

# Internal:
from .authorities import check_age_days
from .ids import ID_PATTERN
from .registry.model import CHANGE_STATES, Authority
from .registry.store import AuthorityStore
from .sources.normalize import quote_in_text
from .workspace import Matter, WorkspaceConfig




# ==============================
# CONSTANTS
# ==============================

_BRACKET = re.compile(r"\[([^\[\]\n]{1,300})\]")
_SRC_COMMENT = re.compile(r"<!--\s*src:(.*?)-->", re.S)
_QUOTE = re.compile(r"(?:«([^»]{1,4000})»|“([^”]{1,4000})”)\s*(\[[^\[\]\n]{1,300}\]|<!--\s*src:.*?-->)", re.S)
_REPLACES = re.compile(r"^\s*(?:\*\*)?Replaces:(?:\*\*)?\s*(.+)$", re.M)
_FACT_ROW = re.compile(r"^\|\s*(H-\d{3,})\s*\|", re.M)
_DOC_ROW = re.compile(r"^\|\s*(DOC-\d{3,})\s*\|", re.M)
_DECISION_HEADING = re.compile(r"^#{2,3}\s+(D-\d{3,})\b", re.M)

# Mentions of legal rules (articles, laws, rulings) that should carry an [A-…] id.
_LEGAL_REFERENCE = re.compile(
    r"\bart(?:ículo|iculo|s?\.)\s*\d+|\b(?:Ley(?: Orgánica)?|LO|Real Decreto(?:-ley| Legislativo)?|RD|RDL|Decreto(?:-ley)?|"
    r"Orden|Reglamento|Directiva)\s+(?:\(UE\)\s*)?(?:n\.?º\s*)?\d+/\d{2,4}|\b(?:STS|STC|ATC|ATS|STSJ|SAP|SAN|STJUE|"
    r"Sentencia del Tribunal)\b|ECLI:",
    re.IGNORECASE,
)

# Folders of the matter whose Markdown files are checked.
CHECKED_FOLDERS = ("analysis", "drafts")




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class Finding:
    """
    One problem found in a file.

    Attributes:
        level (str): ``error`` or ``warning``.
        line (int): 1-based line where the problem starts.
        message (str): What is wrong and how to fix it.
    """

    level: str
    line: int
    message: str

    def render(self, path: str) -> str:
        """
        Format the finding like a compiler message.

        Args:
            path (str): The file it belongs to.

        Returns:
            str: ``path:line: level: message``.
        """
        return f"{path}:{self.line}: {self.level}: {self.message}"


class CitationChecker:
    """
    Check the references of a matter's memos and drafts.

    Args:
        matter (Matter): The matter.
        store (AuthorityStore): The matter's registry.
        config (WorkspaceConfig): Workspace settings (``stale_days``).
        now (dt.datetime): The current time, to judge stale checks.
    """

    def __init__(self, matter: Matter, store: AuthorityStore, config: WorkspaceConfig, now: dt.datetime) -> None:
        self.matter = matter
        self.store = store
        self.config = config
        self.now = now
        self._entries: Optional[dict[str, Authority]] = None
        self._load_problems: list[str] = []

    # -- lookups -----------------------------------------------------------------
    def _authorities(self) -> dict[str, Authority]:
        """
        Load the registry once.

        Returns:
            dict[str, Authority]: The readable entries by id (unreadable ones are kept as problems).
        """
        if self._entries is None:
            entries, problems = self.store.all_lenient()
            self._entries = {e.id: e for e in entries}
            self._load_problems = problems
        return self._entries

    def _ids_in_file(self, path: Path, pattern: re.Pattern[str]) -> set[str]:
        """
        Collect the ids a file defines.

        Args:
            path (Path): The file to read.
            pattern (re.Pattern[str]): Pattern whose first group is the id.

        Returns:
            set[str]: The ids found (empty if the file does not exist).
        """
        try:
            return set(pattern.findall(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return set()

    def _known(self) -> dict[str, set[str]]:
        """
        Collect every existing fact, document, decision and deadline id.

        Returns:
            dict[str, set[str]]: The ids by prefix (``H``, ``DOC``, ``D``, ``P``).
        """
        deadlines = {p.stem for p in self.matter.deadlines_dir.glob("P-*.json")} if self.matter.deadlines_dir.is_dir() else set()
        return {
            "H": self._ids_in_file(self.matter.facts_md, _FACT_ROW),
            "DOC": self._ids_in_file(self.matter.evidence_md, _DOC_ROW),
            "D": self._ids_in_file(self.matter.decisions_md, _DECISION_HEADING),
            "P": deadlines,
        }

    # -- checks --------------------------------------------------------------------
    def check_text(self, text: str) -> list[Finding]:
        """
        Check the references and quotes of a text.

        Args:
            text (str): Content of a memo or draft.

        Returns:
            list[Finding]: Errors and warnings, sorted by line.
        """
        findings: list[Finding] = []
        authorities = self._authorities()
        known = self._known()
        for problem in self._load_problems:
            findings.append(Finding("error", 1, f"unreadable registry entry: {problem}"))

        # Every referenced id must exist; authorities are checked once each, at their first use.
        seen_authorities: dict[str, int] = {}
        for ref, line in references(text):
            prefix = ref.split("-", 1)[0]
            if prefix == "A":
                seen_authorities.setdefault(ref, line)
            elif ref not in known[prefix]:
                where = {"H": "facts/FACTS.md", "DOC": "EVIDENCE.md", "D": "DECISIONS.md", "P": "deadlines/"}[prefix]
                findings.append(Finding("error", line, f"{ref} does not exist in {where}"))

        for ref, line in seen_authorities.items():
            findings.extend(self._authority_findings(ref, line, authorities))

        # Literal quotes must appear in the snapshot of at least one authority they cite.
        for match in _QUOTE.finditer(text):
            quote = match.group(1) or match.group(2) or ""
            line = _line_of(text, match.start())
            cited = [i for i in _ids_in(match.group(3), "A") if i in authorities]
            if not cited:
                continue  # unknown ids are already reported above
            if not any(self._quote_matches(authorities[i], quote) for i in cited):
                findings.append(
                    Finding("error", line, f"quote not found in the snapshot of {', '.join(cited)}: «{quote[:80]}…»")
                )

        # Paragraphs that mention a legal rule without any authority id.
        offset = 0
        for paragraph in re.split(r"\n\s*\n", text):
            start = text.find(paragraph, offset)
            offset = start + len(paragraph)
            if _LEGAL_REFERENCE.search(paragraph) and not any(r.startswith("A-") for r, _ in references(paragraph)):
                findings.append(
                    Finding("warning", _line_of(text, max(start, 0)),
                            "legal reference without an [A-…] id: cite a registered authority or ask for one")
                )
        return sorted(findings, key=lambda f: (f.line, f.level))

    def _quote_matches(self, entry: Authority, quote: str) -> bool:
        """
        Check a quote against an authority's snapshot.

        Args:
            entry (Authority): The cited authority.
            quote (str): The quoted text.

        Returns:
            bool: True if the quote appears literally; False otherwise or if the snapshot is missing.
        """
        try:
            return quote_in_text(quote, self.store.snapshot_text(entry))
        except Exception:  # noqa: BLE001 - a missing snapshot is reported as a non-match
            return False

    def _authority_findings(self, ref: str, line: int, authorities: dict[str, Authority]) -> list[Finding]:
        """
        Judge one cited authority.

        Args:
            ref (str): The cited id.
            line (int): Line of its first use.
            authorities (dict[str, Authority]): The registry by id.

        Returns:
            list[Finding]: Problems with that authority (empty if none).
        """
        entry = authorities.get(ref)
        if entry is None:
            return [Finding("error", line, f"{ref} is not registered (authorities/{ref}.json)")]
        out: list[Finding] = []
        if not entry.is_active:
            return [Finding("error", line, f"{ref} is superseded by {entry.superseded_by}: cite that one")]
        state = entry.last_check.state
        if state == "annulled":
            out.append(Finding("error", line, f"{ref} is annulled according to its source"))
        elif state == "derogated":
            # Derogated after the as_of date: it may still govern the facts (transitional rules).
            derogated_on = entry.derogation_date()
            if derogated_on is None or derogated_on <= entry.as_of_date:
                out.append(Finding("error", line, f"{ref} was not in force on its as_of date ({entry.as_of})"))
            else:
                out.append(Finding("warning", line, f"{ref} was derogated on {derogated_on}, after {entry.as_of}: say so and check transitional rules"))
        elif state in CHANGE_STATES:
            out.append(Finding("warning", line, f"{ref}: last check found '{state}' — see `legal-sources show {ref}`"))
        elif state == "unreachable":
            out.append(Finding("warning", line, f"{ref}: the source was unreachable at the last check"))
        age = check_age_days(entry, self.now)
        if age is None or age > self.config.stale_days:
            out.append(Finding("warning", line, f"{ref}: last checked {entry.last_check.at}, more than {self.config.stale_days} days ago — run `legal-sources verify`"))
        if entry.verification == "metadata_only":
            out.append(Finding("warning", line, f"{ref} is metadata-only: it supports that the norm exists, not what it says"))
        return out

    def check_file(self, path: Path) -> list[Finding]:
        """
        Check a file.

        Args:
            path (Path): A memo or draft.

        Returns:
            list[Finding]: Errors and warnings, sorted by line.
        """
        return self.check_text(path.read_text(encoding="utf-8"))

    def current_files(self) -> list[Path]:
        """
        List the memos and drafts that are still current.

        Returns:
            list[Path]: Markdown files in ``analysis/`` and ``drafts/`` that no other file replaces.
        """
        files: list[Path] = []
        for folder in CHECKED_FOLDERS:
            base = self.matter.path / folder
            if base.is_dir():
                files.extend(sorted(p for p in base.rglob("*.md") if p.is_file()))
        replaced = replaced_files(p.read_text(encoding="utf-8", errors="replace") for p in files)
        return [p for p in files if p.name not in replaced]




# ==============================
# FUNCTIONS
# ==============================

def _line_of(text: str, offset: int) -> int:
    """
    Convert a character offset into a line number.

    Args:
        text (str): The text.
        offset (int): Character offset into ``text``.

    Returns:
        int: The 1-based line number.
    """
    return text.count("\n", 0, offset) + 1


def _ids_in(fragment: str, prefix: Optional[str] = None) -> list[str]:
    """
    Extract ids from a fragment of text.

    Args:
        fragment (str): The text inside a bracket or a source comment.
        prefix (Optional[str]): Keep only ids with this prefix.

    Returns:
        list[str]: The ids in order of appearance.
    """
    ids = [f"{m.group(1)}-{m.group(2)}" for m in ID_PATTERN.finditer(fragment)]
    return [i for i in ids if prefix is None or i.startswith(prefix + "-")]


def references(text: str) -> list[tuple[str, int]]:
    """
    Find every id referenced in brackets or source comments.

    Args:
        text (str): Content of a memo or draft.

    Returns:
        list[tuple[str, int]]: Pairs of (id, line).
    """
    found: list[tuple[str, int]] = []
    for pattern in (_BRACKET, _SRC_COMMENT):
        for match in pattern.finditer(text):
            line = _line_of(text, match.start())
            found.extend((i, line) for i in _ids_in(match.group(1)))
    return found


def replaced_files(texts: Iterable[str]) -> set[str]:
    """
    Collect the file names listed on ``Replaces:`` lines.

    Args:
        texts (Iterable[str]): Contents of memos or drafts (only their header is read).

    Returns:
        set[str]: Names of the files that are replaced.
    """
    names: set[str] = set()
    for text in texts:
        for match in _REPLACES.finditer(text[:4000]):
            names.update(n.strip().strip("`") for n in re.split(r"[,;]", match.group(1)) if n.strip())
    return names
