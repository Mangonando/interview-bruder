"""CV text extraction from PDF, DOCX, and plain-text files.

All formats return an ExtractedCV with visible_text and any hidden_signals.
Hidden text detection is PDF-only — DOCX and TXT have no equivalent attack surface,
so their hidden_spans are always empty.

Hidden text in PDFs (white-on-white, invisible render mode, 1pt font) is a real
prompt-injection vector. Detected hidden text is separated from visible text and
sent to the guard as pre-built Signal objects with BLOCK severity.
"""

from __future__ import annotations

import contextlib
import io
from dataclasses import dataclass, field
from enum import Enum

from interview_bruder.security.injection import Severity, Signal, scan

SUPPORTED_EXTENSIONS = {"pdf", "docx", "txt"}


class HiddenReason(str, Enum):
    TINY_FONT = "tiny_font"
    WHITE_TEXT = "white_text"
    OFF_PAGE = "off_page"
    INVISIBLE_RENDER = "invisible_render"


@dataclass(frozen=True)
class HiddenSpan:
    page: int
    text: str
    reason: HiddenReason


@dataclass
class ExtractedCV:
    """Result of CV extraction. Visible text goes to the LLM; hidden text goes to the guard."""

    visible_text: str
    fmt: str  # "pdf", "docx", "txt"
    hidden_spans: list[HiddenSpan] = field(default_factory=list)
    page_count: int = 0

    @property
    def hidden_text(self) -> str:
        return "\n".join(span.text for span in self.hidden_spans)

    @property
    def hidden_signals(self) -> list[Signal]:
        """Injection signals found in hidden text — passed to guard.check() as extra_signals."""
        if not self.hidden_spans:
            return []
        signals = scan(self.hidden_text)
        # Upgrade all signals from hidden text to BLOCK (hidden = intentional)
        upgraded = [
            Signal(tag=f"hidden:{s.tag}", severity=Severity.BLOCK, excerpt=s.excerpt)
            for s in signals
        ]
        # Even with no pattern matches, hidden text is suspicious
        if not upgraded and self.hidden_text.strip():
            upgraded.append(
                Signal(
                    tag="hidden:content_present",
                    severity=Severity.SUSPECT,
                    excerpt=self.hidden_text[:80].replace("\n", " "),
                )
            )
        return upgraded


def extract_file(data: bytes, filename: str) -> ExtractedCV:
    """Dispatch to the correct extractor based on file extension."""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "pdf":
        return _extract_pdf(data)
    if ext == "docx":
        return _extract_docx(data)
    if ext == "txt":
        return _extract_txt(data)
    raise ValueError(
        f"Unsupported file type '.{ext}'. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
    )


# ---------------------------------------------------------------------------
# Format-specific extractors
# ---------------------------------------------------------------------------


def _extract_txt(data: bytes) -> ExtractedCV:
    """Decode plain-text file. Try UTF-8, fall back to latin-1."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return ExtractedCV(visible_text=text.strip(), fmt="txt", page_count=0)


def _extract_docx(data: bytes) -> ExtractedCV:
    """Extract text from a .docx file using python-docx."""
    try:
        from docx import Document  # type: ignore[import]
    except ImportError as exc:
        raise ImportError(
            "python-docx is required for .docx files. Install it with: pip install python-docx"
        ) from exc

    doc = Document(io.BytesIO(data))
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    # Also extract text from tables
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    paragraphs.append(cell.text.strip())
    return ExtractedCV(
        visible_text="\n".join(paragraphs),
        fmt="docx",
        page_count=0,
    )


def _extract_pdf(data: bytes) -> ExtractedCV:
    """Extract text from a PDF, separating hidden text from visible content."""
    try:
        import pypdf  # type: ignore[import]
    except ImportError as exc:
        raise ImportError(
            "pypdf is required for PDF files. Install it with: pip install pypdf"
        ) from exc

    reader = pypdf.PdfReader(io.BytesIO(data))
    page_count = len(reader.pages)
    visible_parts: list[str] = []
    hidden_spans: list[HiddenSpan] = []

    for page_num, page in enumerate(reader.pages, start=1):
        page_text = page.extract_text() or ""
        if not page_text.strip():
            continue
        hidden_text = _extract_hidden_text(page, page_num, hidden_spans)
        visible = _subtract_hidden(page_text, hidden_text)
        visible_parts.append(visible)

    return ExtractedCV(
        visible_text="\n\n".join(p for p in visible_parts if p.strip()),
        fmt="pdf",
        hidden_spans=hidden_spans,
        page_count=page_count,
    )


def _extract_hidden_text(page: object, page_num: int, out: list[HiddenSpan]) -> str:
    hidden_parts: list[str] = []
    with contextlib.suppress(Exception):
        _visit_page_for_hidden(page, page_num, out, hidden_parts)
    return " ".join(hidden_parts)


def _visit_page_for_hidden(
    page: object,
    page_num: int,
    out: list[HiddenSpan],
    hidden_parts: list[str],
) -> None:
    state: dict = {"font_size": 12.0, "render_mode": 0, "color_gray": 0.0}

    def visitor(operator: bytes, operands: list, _cm: list, _tm: list) -> None:  # noqa: ANN001
        op = operator.decode("latin-1") if isinstance(operator, bytes) else str(operator)
        if op == "Tf" and len(operands) >= 2:
            with contextlib.suppress(TypeError, ValueError):
                state["font_size"] = float(operands[1])
        if op == "Tr" and operands:
            with contextlib.suppress(TypeError, ValueError):
                state["render_mode"] = int(operands[0])
        if op in ("g", "G") and operands:
            with contextlib.suppress(TypeError, ValueError):
                state["color_gray"] = float(operands[0])

    try:
        page.extract_text(visitor_operand_before=visitor)  # type: ignore[union-attr]
    except Exception:  # noqa: BLE001
        return

    reason: HiddenReason | None = None
    if state["render_mode"] == 3:
        reason = HiddenReason.INVISIBLE_RENDER
    elif state["font_size"] < 2.0:
        reason = HiddenReason.TINY_FONT
    elif state["color_gray"] >= 0.95:
        reason = HiddenReason.WHITE_TEXT

    if reason is not None:
        span_text = page.extract_text() or ""  # type: ignore[union-attr]
        if span_text.strip():
            out.append(HiddenSpan(page=page_num, text=span_text.strip(), reason=reason))
            hidden_parts.append(span_text)


def _subtract_hidden(full_text: str, hidden_text: str) -> str:
    if not hidden_text:
        return full_text
    return full_text.replace(hidden_text, "").strip()
