"""HTTP access, behind a small interface so that adapters can be tested offline.

``UrllibClient`` is the default. ``CurlClient`` is a fallback for systems
whose Python TLS stack cannot talk to a server (the macOS system Python 3.9
links an old LibreSSL). ``FallbackClient`` combines them.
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
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional, Protocol

# Internal:
from .. import TOOL_VERSION
from ..errors import SourceError




# ==============================
# CONSTANTS
# ==============================

# Generic on purpose: no user, project or contact details leave the machine.
USER_AGENT = f"legal-agents/{TOOL_VERSION}"
DEFAULT_TIMEOUT_S = 45
MAX_BODY_BYTES = 40 * 1024 * 1024




# ==============================
# CLASSES
# ==============================

@dataclass(frozen=True)
class HttpResponse:
    """
    An HTTP response.

    Attributes:
        url (str): Final URL, after redirects.
        status (int): HTTP status code.
        body (bytes): Response body.
        headers (Mapping[str, str]): Response headers, with lowercase names.
    """

    url: str
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)

    @property
    def content_type(self) -> str:
        """str: The media type, lowercase and without parameters (e.g. ``text/html``)."""
        return self.headers.get("content-type", "").split(";")[0].strip().lower()

    def text(self) -> str:
        """
        Decode the body with the charset of the ``Content-Type`` header.

        Returns:
            str: The decoded body (UTF-8, with replacement characters, as a fallback).
        """
        charset = "utf-8"
        for part in self.headers.get("content-type", "").split(";")[1:]:
            key, _, value = part.strip().partition("=")
            if key.lower() == "charset" and value:
                charset = value.strip('"').lower()
        try:
            return self.body.decode(charset)
        except (LookupError, UnicodeDecodeError):
            return self.body.decode("utf-8", errors="replace")


class HttpClient(Protocol):
    """
    Minimal HTTP client used by the source adapters.
    """

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None) -> HttpResponse:
        """
        Send a GET request.

        Args:
            url (str): URL to fetch.
            headers (Optional[Mapping[str, str]]): Extra request headers.

        Returns:
            HttpResponse: The response, whatever its HTTP status.

        Raises:
            SourceError: The request produced no HTTP response (transport failure).
        """
        ...


class TransportError(SourceError):
    """
    The request never produced an HTTP response (DNS, TLS, timeout...).
    """


class UrllibClient:
    """
    HTTP client on top of ``urllib``.

    Args:
        timeout_s (int): Timeout of each request, in seconds.
    """

    def __init__(self, timeout_s: int = DEFAULT_TIMEOUT_S) -> None:
        self.timeout_s = timeout_s

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None) -> HttpResponse:
        """
        Send a GET request.

        Args:
            url (str): URL to fetch.
            headers (Optional[Mapping[str, str]]): Extra request headers.

        Returns:
            HttpResponse: The response, whatever its HTTP status.

        Raises:
            TransportError: DNS, TLS, timeout or another failure without a response.
        """
        request = urllib.request.Request(url, method="GET")
        request.add_header("User-Agent", USER_AGENT)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:  # noqa: S310 (allowlisted hosts)
                body = response.read(MAX_BODY_BYTES + 1)
                return HttpResponse(
                    url=response.geturl(),
                    status=response.status,
                    body=body[:MAX_BODY_BYTES],
                    headers={k.lower(): v for k, v in response.headers.items()},
                )
        except urllib.error.HTTPError as exc:
            # An HTTP error status is still a response: return it so the caller decides.
            return HttpResponse(
                url=url,
                status=exc.code,
                body=exc.read() if exc.fp else b"",
                headers={k.lower(): v for k, v in (exc.headers or {}).items()},
            )
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise TransportError(f"cannot reach {url}: {exc}") from None


class CurlClient:
    """
    HTTP client that runs the system ``curl`` (GET only, redirects followed).

    Args:
        timeout_s (int): Timeout of each request, in seconds.
        executable (Optional[str]): Path to ``curl`` (default: found on the PATH).
    """

    def __init__(self, timeout_s: int = DEFAULT_TIMEOUT_S, executable: Optional[str] = None) -> None:
        self.timeout_s = timeout_s
        self.executable = executable or shutil.which("curl") or "curl"

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None) -> HttpResponse:
        """
        Send a GET request with ``curl``.

        Args:
            url (str): URL to fetch.
            headers (Optional[Mapping[str, str]]): Extra request headers.

        Returns:
            HttpResponse: The response, whatever its HTTP status.

        Raises:
            TransportError: ``curl`` failed or timed out.
        """
        with tempfile.TemporaryDirectory(prefix="legal-agents-") as tmp:
            body_path = Path(tmp) / "body"
            head_path = Path(tmp) / "headers"
            command = [
                self.executable, "--silent", "--show-error", "--location", "--get",
                "--max-time", str(self.timeout_s), "--max-filesize", str(MAX_BODY_BYTES),
                "--user-agent", USER_AGENT, "--output", str(body_path),
                "--dump-header", str(head_path), "--write-out", "%{http_code} %{url_effective}",
            ]
            for key, value in (headers or {}).items():
                command += ["--header", f"{key}: {value}"]
            command.append(url)
            try:
                done = subprocess.run(command, capture_output=True, text=True, timeout=self.timeout_s + 5)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise TransportError(f"curl failed for {url}: {exc}") from None
            if done.returncode != 0:
                raise TransportError(f"curl failed for {url}: {done.stderr.strip()}")
            code, _, effective = done.stdout.strip().partition(" ")
            return HttpResponse(
                url=effective or url,
                status=int(code or 0),
                body=body_path.read_bytes() if body_path.exists() else b"",
                headers=_last_header_block(head_path.read_text(errors="replace") if head_path.exists() else ""),
            )


class FallbackClient:
    """
    Use a primary client and, on a transport error, retry once with a fallback.

    Args:
        primary (HttpClient): Client tried first.
        fallback (HttpClient): Client used when the primary cannot connect.
    """

    def __init__(self, primary: HttpClient, fallback: HttpClient) -> None:
        self.primary = primary
        self.fallback = fallback

    def get(self, url: str, headers: Optional[Mapping[str, str]] = None) -> HttpResponse:
        """
        Send a GET request, falling back on transport errors.

        Args:
            url (str): URL to fetch.
            headers (Optional[Mapping[str, str]]): Extra request headers.

        Returns:
            HttpResponse: The response of whichever client got one.

        Raises:
            TransportError: Both clients failed.
        """
        try:
            return self.primary.get(url, headers)
        except TransportError:
            return self.fallback.get(url, headers)




# ==============================
# FUNCTIONS
# ==============================

def _last_header_block(raw: str) -> dict[str, str]:
    """
    Parse the headers of the final response (curl dumps one block per redirect).

    Args:
        raw (str): The header dump written by ``curl --dump-header``.

    Returns:
        dict[str, str]: Headers of the last response, with lowercase names.
    """
    blocks = [b for b in raw.replace("\r\n", "\n").split("\n\n") if b.strip()]
    headers: dict[str, str] = {}
    for line in (blocks[-1].splitlines()[1:] if blocks else []):
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip().lower()] = value.strip()
    return headers


def default_client() -> HttpClient:
    """
    Build the client the tools use by default.

    Returns:
        HttpClient: ``urllib`` with a ``curl`` fallback when ``curl`` is installed.
    """
    if shutil.which("curl"):
        return FallbackClient(UrllibClient(), CurlClient())
    return UrllibClient()


def require_ok(response: HttpResponse, what: str) -> HttpResponse:
    """
    Accept only a successful response with a body.

    Args:
        response (HttpResponse): The response to check.
        what (str): What was requested, for the error message.

    Returns:
        HttpResponse: The same response.

    Raises:
        SourceError: The status is not 200 or the body is empty.
    """
    if response.status != 200:
        raise SourceError(f"{what}: HTTP {response.status} from {response.url}")
    if not response.body:
        raise SourceError(f"{what}: empty response from {response.url}")
    return response
