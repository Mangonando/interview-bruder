"""Document rendering: Markdown, DOCX, and PDF output for CVs and cover letters.

PII reinjection: the pipeline redacts PII before sending text to the LLM. After
tailoring, PIIVault.restore() puts real names/emails/phones back into the output.

Dependencies:
- python-docx (in project deps) — for .docx export
- fpdf2 (in project deps) — for .pdf export
"""

from __future__ import annotations

import io
import re

from interview_bruder.schemas import (
    BulletDecision,
    CoverLetter,
    ParsedCV,
    TailoredBullet,
    TailoredCV,
)
from interview_bruder.security.pii import PIIVault

_INLINE_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
_YEAR_RE = re.compile(r"\b(\d{4})\b")


def _clean_summary(text: str, parsed_title: str | None, max_sentences: int = 3) -> str:
    """Strip a leading standalone title line and truncate to max_sentences."""
    if not text:
        return text
    # Remove a leading title line: ALL CAPS, short, no sentence punctuation
    lines = text.split("\n")
    first = lines[0].strip()
    is_title_line = (first.isupper() and len(first.split()) <= 6 and "." not in first) or (
        parsed_title is not None and first.upper() == parsed_title.upper()
    )
    if is_title_line and len(lines) > 1:
        text = "\n".join(lines[1:]).strip()
    # Truncate to max_sentences
    sentences = _SENTENCE_END_RE.split(text.strip())
    return " ".join(sentences[:max_sentences])


def _effective_bullet(tb: TailoredBullet) -> str | None:
    if tb.decision is BulletDecision.DROP:
        return None
    if tb.decision is BulletDecision.REVISE and tb.revised:
        return tb.revised
    return tb.original


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


_DEFAULT_SECTION_ORDER = [
    "profile",
    "experience",
    "education",
    "skills",
    "certifications",
    "languages",
    "projects",
]


def cv_to_markdown(parsed: ParsedCV, tailored: TailoredCV, vault: PIIVault | None = None) -> str:
    """Render a tailored CV as Markdown, then restore any redacted PII."""
    lines: list[str] = []

    # Header — centered using HTML (renders in Streamlit and GitHub Markdown)
    c = parsed.contact
    lines.append('<div align="center">')
    lines.append("")
    lines.append(f"# {c.name}")

    contact_parts = [p for p in [c.location, c.email] if p]
    link_parts = []
    if c.linkedin:
        link_parts.append(f"[LinkedIn]({c.linkedin})")
    if c.github:
        link_parts.append(f"[GitHub]({c.github})")
    if c.website:
        link_parts.append(f"[Website]({c.website})")
    header_row = " | ".join(contact_parts + link_parts)
    if header_row:
        lines.append(header_row)

    adapted_title = tailored.adapted_title or parsed.title
    if adapted_title:
        lines.append(f"***{adapted_title}***")

    lines.append("")
    lines.append("</div>")
    lines.append("")

    section_order = parsed.section_order or _DEFAULT_SECTION_ORDER
    tailored_by_key = {(r.title, r.company): r for r in tailored.roles}
    all_skills = list(parsed.skills)
    for skill in tailored.new_skills:
        if skill not in all_skills:
            all_skills.append(skill)
    _edu_cert_rendered = False

    for section in section_order:
        if section == "profile":
            raw = tailored.summary or parsed.summary
            summary = _clean_summary(raw or "", parsed.title)
            if summary:
                lines.append("## Profile")
                lines.append(summary)
                lines.append("")

        elif section == "experience":
            if parsed.roles:
                lines.append("## Experience")
                for role in parsed.roles:
                    key = (role.title, role.company)
                    tailored_role = tailored_by_key.get(key)
                    lines.append(f"### {role.title} | {role.company}")
                    date_parts = [role.start]
                    if role.end:
                        date_parts.append(role.end)
                    elif role.start:
                        date_parts.append("Present")
                    lines.append(" - ".join(date_parts))
                    lines.append("")

                    if tailored_role:
                        bullet_map = {tb.original: tb for tb in tailored_role.bullets}
                        for orig_bullet in role.bullets:
                            tb = bullet_map.get(orig_bullet)
                            text = _effective_bullet(tb) if tb else orig_bullet
                            if text:
                                lines.append(f"- {text}")
                    else:
                        for bullet in role.bullets:
                            lines.append(f"- {bullet}")
                    lines.append("")

        elif section in ("education", "certifications"):
            # Education and certifications are merged into one section to save space.
            # We render this block only once (the first time either section is encountered).
            if not _edu_cert_rendered:
                _edu_cert_rendered = True
                has_edu = bool(parsed.education)
                # Deduplicate: skip certs whose text appears in an education entry.
                edu_texts = {edu.degree.lower() for edu in parsed.education}
                unique_certs = [
                    c for c in parsed.certifications if not any(t in c.lower() for t in edu_texts)
                ]
                if has_edu or unique_certs:
                    lines.append("## Education & Certifications")
                    # Build a unified list of (year_str, bullet_text) then sort newest→oldest.
                    entries: list[tuple[str, str]] = []
                    for edu in parsed.education:
                        edu_line = f"{edu.degree} | {edu.institution}"
                        if edu.year:
                            edu_line += f" ({edu.year})"
                        year_key = edu.year[:4] if edu.year else ""
                        entries.append((year_key, edu_line))
                    for cert in unique_certs:
                        m = _YEAR_RE.search(cert)
                        year_key = m.group(1) if m else ""
                        entries.append((year_key, cert))
                    entries.sort(key=lambda t: t[0], reverse=True)
                    for _, text in entries:
                        lines.append(f"- {text}")
                    lines.append("")

        elif section == "skills":
            if all_skills:
                lines.append("## Skills")
                lines.append(", ".join(all_skills))
                lines.append("")

        elif section == "languages":
            if parsed.languages:
                lines.append("## Languages")
                for lang in parsed.languages:
                    lines.append(f"- {lang}")
                lines.append("")

        elif section == "projects":
            if parsed.projects:
                lines.append("## Projects")
                for proj in parsed.projects:
                    proj_line = f"**{proj.name}**"
                    if proj.description:
                        proj_line += f" {proj.description}"
                    if proj.year:
                        proj_line += f" ({proj.year})"
                    if proj.url:
                        proj_line += f" — [{proj.url}]({proj.url})"
                    lines.append(proj_line)
                    for bullet in proj.bullets:
                        lines.append(f"- {bullet}")
                    lines.append("")

    markdown = "\n".join(lines)
    if vault:
        markdown = vault.restore(markdown)
    return markdown


def render_cv(parsed: ParsedCV, tailored: TailoredCV, vault: PIIVault | None = None) -> str:
    return cv_to_markdown(parsed, tailored, vault)


def render_cover_letter(letter: CoverLetter, vault: PIIVault | None = None) -> str:
    lines = [letter.salutation, "", letter.body]
    text = "\n".join(lines)
    if vault:
        text = vault.restore(text)
    return text


# ---------------------------------------------------------------------------
# DOCX export
# ---------------------------------------------------------------------------


def cv_to_docx_bytes(
    parsed: ParsedCV,
    tailored: TailoredCV,
    vault: PIIVault | None = None,
) -> bytes:
    """Render a tailored CV as .docx. Requires python-docx."""
    try:
        from docx import Document  # type: ignore[import]
        from docx.shared import Pt  # type: ignore[import]
    except ImportError as exc:
        raise ImportError(
            "python-docx is required for .docx export. Install: pip install python-docx"
        ) from exc

    try:
        from docx.enum.text import WD_ALIGN_PARAGRAPH  # type: ignore[import]
    except ImportError:
        WD_ALIGN_PARAGRAPH = None  # type: ignore[assignment]

    doc = Document()
    markdown = cv_to_markdown(parsed, tailored, vault)

    centered = False
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped == '<div align="center">':
            centered = True
            continue
        if stripped == "</div>":
            centered = False
            continue

        if line.startswith("# "):
            h = doc.add_heading(line[2:], level=1)
            if centered and WD_ALIGN_PARAGRAPH:
                h.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.startswith("### "):
            doc.add_heading(line[4:], level=3)
        elif line.startswith("- "):
            doc.add_paragraph(line[2:], style="List Bullet")
        elif stripped.startswith("***") and stripped.endswith("***") and len(stripped) > 6:
            p = doc.add_paragraph()
            run = p.add_run(stripped[3:-3])
            run.bold = True
            run.italic = True
            if centered and WD_ALIGN_PARAGRAPH:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif stripped.startswith("**") and stripped.endswith("**") and len(stripped) > 4:
            p = doc.add_paragraph()
            run = p.add_run(stripped[2:-2])
            run.bold = True
            p.style.font.size = Pt(11)
        elif stripped.startswith("*") and stripped.endswith("*") and len(stripped) > 2:
            p = doc.add_paragraph()
            run = p.add_run(stripped[1:-1])
            run.italic = True
            if centered and WD_ALIGN_PARAGRAPH:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif stripped:
            p = doc.add_paragraph(line)
            p.style.font.size = Pt(11)
            if centered and WD_ALIGN_PARAGRAPH:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            doc.add_paragraph("")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def cover_letter_to_docx_bytes(letter: CoverLetter, vault: PIIVault | None = None) -> bytes:
    """Render a cover letter as .docx. Requires python-docx."""
    try:
        from docx import Document  # type: ignore[import]
    except ImportError as exc:
        raise ImportError(
            "python-docx is required for .docx export. Install: pip install python-docx"
        ) from exc

    doc = Document()
    text = render_cover_letter(letter, vault)
    for line in text.splitlines():
        if line.strip():
            doc.add_paragraph(line)
        else:
            doc.add_paragraph("")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# PDF export
# ---------------------------------------------------------------------------


def _fpdf() -> object:
    try:
        from fpdf import FPDF  # type: ignore[import]

        return FPDF
    except ImportError as exc:
        raise ImportError("fpdf2 is required for PDF export. Install: pip install fpdf2") from exc


def _write_mixed_bold(pdf: object, line: str, sz: dict, lh: dict) -> None:
    """Render a line that contains inline **bold** segments using fpdf write()."""
    parts = _INLINE_BOLD_RE.split(line)
    for i, part in enumerate(parts):
        if not part:
            continue
        pdf.set_font("Helvetica", "B" if i % 2 == 1 else "", sz["body"])
        pdf.write(lh["body"], _safe(part))
    pdf.ln()


# Base font sizes (pt) and line heights (mm) at scale 1.0.
# Compact defaults: section/role headers match body size (just bold) to save vertical space.
_CV_FONT_SIZES = {"h1": 15.0, "h2": 10.0, "h3": 10.0, "italic": 10.0, "body": 9.5}
_CV_LINE_HEIGHTS = {"h1": 8.5, "h2": 6.0, "h3": 6.0, "italic": 6.0, "body": 5.5}
_CV_MARGIN_DEFAULT = 14.0  # mm


def _render_cv_pdf_at_scale(markdown: str, scale: float, margin: float) -> tuple[bytes, int]:
    """Render CV markdown to PDF at the given scale and margin. Returns (bytes, page_count)."""
    FPDF = _fpdf()
    sz = {k: v * scale for k, v in _CV_FONT_SIZES.items()}
    lh = {k: v * scale for k, v in _CV_LINE_HEIGHTS.items()}
    sp = scale  # spacer multiplier — blank lines and section gaps shrink with font

    pdf = FPDF()
    pdf.set_margins(margin, margin, margin)
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=margin)

    w = pdf.epw
    centered = False
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped == '<div align="center">':
            centered = True
            continue
        if stripped == "</div>":
            centered = False
            continue

        align = "C" if centered else "L"
        pdf.set_x(pdf.l_margin)

        if line.startswith("# "):
            pdf.set_font("Helvetica", "B", sz["h1"])
            pdf.multi_cell(w, lh["h1"], _safe(line[2:]), align=align)
            pdf.ln(1 * sp)
        elif line.startswith("## "):
            pdf.set_font("Helvetica", "B", sz["h2"])
            pdf.ln(2 * sp)
            pdf.multi_cell(w, lh["h2"], _safe(line[3:]), align=align)
        elif line.startswith("### "):
            pdf.set_font("Helvetica", "B", sz["h3"])
            pdf.multi_cell(w, lh["h3"], _safe(line[4:]), align=align)
        elif line.startswith("- "):
            pdf.set_font("Helvetica", "", sz["body"])
            pdf.multi_cell(w, lh["body"], "\xb7 " + _safe(line[2:]))
        elif stripped.startswith("***") and stripped.endswith("***") and len(stripped) > 6:
            pdf.set_font("Helvetica", "BI", sz["italic"])
            pdf.multi_cell(w, lh["italic"], _safe(stripped[3:-3]), align=align)
        elif stripped.startswith("**") and stripped.endswith("**") and len(stripped) > 4:
            pdf.set_font("Helvetica", "B", sz["body"])
            pdf.multi_cell(w, lh["body"], _safe(stripped[2:-2]))
        elif stripped.startswith("*") and stripped.endswith("*") and len(stripped) > 2:
            pdf.set_font("Helvetica", "I", sz["italic"])
            pdf.multi_cell(w, lh["italic"], _safe(stripped[1:-1]), align=align)
        elif stripped:
            if "**" in stripped:
                pdf.set_x(pdf.l_margin)
                _write_mixed_bold(pdf, stripped, sz, lh)
            else:
                pdf.set_font("Helvetica", "", sz["body"])
                pdf.multi_cell(w, lh["body"], _safe(line), align=align)
        else:
            pdf.ln(2 * sp)

    return bytes(pdf.output()), pdf.page


def cv_to_pdf_bytes(
    parsed: ParsedCV,
    tailored: TailoredCV,
    vault: PIIVault | None = None,
) -> bytes:
    """Render a tailored CV as a PDF. No page limit — output as many pages as needed."""
    markdown = cv_to_markdown(parsed, tailored, vault)
    pdf_bytes, _ = _render_cv_pdf_at_scale(markdown, 1.0, _CV_MARGIN_DEFAULT)
    return pdf_bytes


def cover_letter_to_pdf_bytes(letter: CoverLetter, vault: PIIVault | None = None) -> bytes:
    """Render a cover letter as a PDF. Requires fpdf2."""
    FPDF = _fpdf()
    text = render_cover_letter(letter, vault)

    pdf = FPDF()
    pdf.set_margins(25, 25, 25)
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=25)

    w = pdf.epw
    for line in text.splitlines():
        pdf.set_x(pdf.l_margin)
        if line.strip():
            pdf.set_font("Helvetica", "", 11)
            pdf.multi_cell(w, 7, _safe(line))
            pdf.ln(2)
        else:
            pdf.ln(3)

    return bytes(pdf.output())


def _safe(text: str) -> str:
    """Normalize common typographic chars then strip anything not encodable in latin-1."""
    text = (
        text.replace("\u2014", " - ")  # EM DASH
        .replace("\u2013", " - ")  # EN DASH
        .replace("\u2018", "'")  # LEFT SINGLE QUOTATION MARK
        .replace("\u2019", "'")  # RIGHT SINGLE QUOTATION MARK
        .replace("\u201c", '"')  # LEFT DOUBLE QUOTATION MARK
        .replace("\u201d", '"')  # RIGHT DOUBLE QUOTATION MARK
        .replace("\u2022", "-")  # BULLET
        .replace("\u2026", "...")  # HORIZONTAL ELLIPSIS
    )
    return text.encode("latin-1", errors="replace").decode("latin-1")
