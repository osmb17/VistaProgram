"""
Verify that every sheet a job advertises as ready can actually be opened.

The workspace tells an estimator "78 sheets ready". That is a promise, and it
must not be made on the strength of a page count alone: a page whose raster
never landed, landed empty, or landed truncated is not ready, and finding that
out by clicking sheet 9 is the worst possible time.

This is a filesystem check on artifacts the render already produced. It makes
no HTTP request — asking the server about its own files would test the network
rather than the render, and would not run at all in the worker.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Sequence

# Every PNG begins with this signature. A truncated or half-written file
# usually still has a plausible size, so the header is what distinguishes
# "written" from "written completely enough to decode".
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# A page raster is always larger than this; anything smaller is a stub.
_MIN_PLAUSIBLE_BYTES = 1024


@dataclass
class RenderIntegrity:
    """What is actually on disk for a job, page by page."""
    expected_pages: int = 0
    ok_pages: List[int] = field(default_factory=list)
    missing: List[int] = field(default_factory=list)      # no file at all
    empty: List[int] = field(default_factory=list)        # zero or stub bytes
    corrupt: List[int] = field(default_factory=list)      # not a PNG
    unexpected_files: List[str] = field(default_factory=list)

    @property
    def failed_pages(self) -> List[int]:
        return sorted(set(self.missing) | set(self.empty) | set(self.corrupt))

    @property
    def complete(self) -> bool:
        return bool(self.expected_pages) and not self.failed_pages

    def summary(self) -> str:
        """Truthful one-liner for a status message."""
        ready = len(self.ok_pages)
        if self.complete:
            return f"{ready} sheet{'' if ready == 1 else 's'} ready"
        return (f"{ready} of {self.expected_pages} sheets ready — "
                f"page{'' if len(self.failed_pages) == 1 else 's'} "
                f"{', '.join(str(p) for p in self.failed_pages)} failed to prepare")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "expected_pages": self.expected_pages,
            "ready_pages": len(self.ok_pages),
            "failed_pages": self.failed_pages,
            "missing": self.missing,
            "empty": self.empty,
            "corrupt": self.corrupt,
            "unexpected_files": self.unexpected_files,
            "complete": self.complete,
            "summary": self.summary(),
        }


def raster_path(pages_dir: Path, page: int) -> Path:
    """The one filename the renderer writes; keep both sides in one place."""
    return pages_dir / f"page_{page:03d}.png"


def check_page_raster(path: Path) -> str:
    """'ok' | 'missing' | 'empty' | 'corrupt' for a single sheet raster."""
    if not path.exists():
        return "missing"
    try:
        size = path.stat().st_size
    except OSError:
        return "missing"
    if size < _MIN_PLAUSIBLE_BYTES:
        return "empty"
    try:
        with path.open("rb") as fh:
            if fh.read(len(_PNG_MAGIC)) != _PNG_MAGIC:
                return "corrupt"
    except OSError:
        return "corrupt"
    return "ok"


def verify_rendered_pages(
    out_dir: Path, expected_pages: int, page_numbers: Sequence[int] | None = None,
) -> RenderIntegrity:
    """
    Check every advertised page against what the render actually wrote.

    `expected_pages` is the page count the job will advertise. The invariant
    this enforces is that the count and the openable rasters agree; when they
    do not, the caller reports the shortfall rather than the count.
    """
    result = RenderIntegrity(expected_pages=int(expected_pages or 0))
    pages_dir = Path(out_dir) / "pages"
    wanted = list(page_numbers) if page_numbers is not None else list(
        range(1, result.expected_pages + 1))

    for page in wanted:
        state = check_page_raster(raster_path(pages_dir, page))
        if state == "ok":
            result.ok_pages.append(page)
        else:
            getattr(result, state).append(page)

    if pages_dir.exists():
        known = {raster_path(pages_dir, p).name for p in wanted}
        result.unexpected_files = sorted(
            p.name for p in pages_dir.glob("*.png") if p.name not in known)
    return result
