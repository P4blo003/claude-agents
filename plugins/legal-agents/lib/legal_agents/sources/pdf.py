"""PDF text extraction through ``pdftotext`` (poppler), when it is installed.

The standard library cannot read PDFs. Without ``pdftotext`` a PDF is still
registered and hashed, but its text is empty, so quotes from it cannot be
checked automatically and a person has to check them.
"""


# ==============================
# IMPORTS
# ==============================

# Future:
from __future__ import annotations

# Standard:
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional




# ==============================
# CONSTANTS
# ==============================

PDFTOTEXT_TIMEOUT_S = 60




# ==============================
# FUNCTIONS
# ==============================

def pdftotext_available() -> bool:
    """
    Whether ``pdftotext`` is on the PATH.

    Returns:
        bool: True if PDFs can be converted to text.
    """
    return shutil.which("pdftotext") is not None


def pdf_to_text(data: bytes) -> Optional[str]:
    """
    Extract the text of a PDF.

    Args:
        data (bytes): The PDF file.

    Returns:
        Optional[str]: The text, or None if ``pdftotext`` is missing, fails or finds no text.
    """
    executable = shutil.which("pdftotext")
    if executable is None:
        return None
    with tempfile.TemporaryDirectory(prefix="legal-agents-pdf-") as tmp:
        source = Path(tmp) / "in.pdf"
        source.write_bytes(data)
        try:
            done = subprocess.run(
                [executable, "-enc", "UTF-8", "-layout", str(source), "-"],
                capture_output=True,
                timeout=PDFTOTEXT_TIMEOUT_S,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
    if done.returncode != 0:
        return None
    text = done.stdout.decode("utf-8", errors="replace").strip()
    return text or None
