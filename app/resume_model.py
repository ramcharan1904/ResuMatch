"""Read a resume into numbered lines, and write it back out without losing any.

Every line of the original becomes a `Line` with a stable id ("L1", "L2", ...). Later steps
refer to lines by id, and the download is built from the same lines, so nothing has to be
guessed twice. See docs/api_contract.md.

No AI calls here, and resume text is never printed or logged.
"""

import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

import pdfplumber
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel

Section = Literal["top", "summary", "experience", "projects", "education", "skills", "other"]
Kind = Literal["heading", "bullet", "text"]


class Line(BaseModel):
    id: str
    section: Section
    kind: Kind
    text: str


class Resume(BaseModel):
    file_name: str
    source: Literal["pdf", "docx"]
    lines: list[Line]


class ResumeError(Exception):
    """A problem with the uploaded file. The message is written for the user."""


# --------------------------------------------------------------------------------------
# Text cleanup
# --------------------------------------------------------------------------------------

# pdfplumber writes unmapped icon glyphs as "(cid:215)"; "\ufffd" and the private-use area
# are icon fonts (FontAwesome, LaTeX bullets) too. None of it is readable text.
_JUNK_RE = re.compile(r"\(cid:\d+\)|[\ufffd\ue000-\uf8ff\u200b]")
_LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}
_BULLET_CHARS = "•●▪◦‣∙·○■□➢►*-–"
# A hand-typed bullet: the marker, then a space ("• Built ..."; "- Built ...").
_TYPED_BULLET_RE = re.compile(r"^\s*[" + re.escape(_BULLET_CHARS) + r"]\s+")
# "Languages: ..." / "RAG & Retrieval: ..." — a label that starts its own line.
_LABEL_RE = re.compile(r"^[A-Z][A-Za-z0-9 &/+.()'-]{0,40}:(\s|$)")


def _normalize(raw: str, strip_marker: bool) -> tuple[str, list[int], int]:
    """Clean `raw` the one way every Line is cleaned, and remember where each output
    character came from. The map is what lets a DOCX edit touch only changed characters.

    Returns (text, index_map, raw_end): text[k] came from raw[index_map[k]]; raw_end is just
    past the last character kept. Whitespace runs collapse to one space, or one tab if the
    run had a tab (tabs separate "company ... dates", so they're kept)."""
    start = 0
    if strip_marker:
        match = _TYPED_BULLET_RE.match(raw)
        if match:
            start = match.end()

    junk = set()
    for match in _JUNK_RE.finditer(raw):
        junk.update(range(match.start(), match.end()))

    out: list[str] = []
    index: list[int] = []
    raw_end = start
    pending_ws = None  # (first raw index, saw a tab)
    for i in range(start, len(raw)):
        if i in junk:
            continue
        char = raw[i]
        if char.isspace():
            if pending_ws is None:
                pending_ws = (i, char == "\t")
            elif char == "\t":
                pending_ws = (pending_ws[0], True)
            continue
        if pending_ws is not None and out:
            out.append("\t" if pending_ws[1] else " ")
            index.append(pending_ws[0])
        pending_ws = None
        for piece in _LIGATURES.get(char, char):
            out.append(piece)
            index.append(i)
        raw_end = i + 1
    return "".join(out), index, raw_end


def _clean(raw: str, strip_marker: bool = False) -> str:
    return _normalize(raw, strip_marker)[0]


# --------------------------------------------------------------------------------------
# Headings and sections (shared by PDF and DOCX)
# --------------------------------------------------------------------------------------

_SECTION_WORDS: list[tuple[str, Section]] = [
    ("work history", "experience"), ("career history", "experience"),
    ("experience", "experience"), ("employment", "experience"),
    ("projects", "projects"), ("project", "projects"),
    ("education", "education"), ("academic", "education"), ("academics", "education"),
    ("programming languages", "skills"),  # before plain "languages" (other)
    ("skills", "skills"), ("skill", "skills"), ("technologies", "skills"),
    ("tech stack", "skills"), ("competencies", "skills"), ("expertise", "skills"),
    ("summary", "summary"), ("profile", "summary"), ("objective", "summary"),
    ("about me", "summary"),
    ("certifications", "other"), ("certification", "other"), ("certificates", "other"),
    ("awards", "other"), ("achievements", "other"), ("publications", "other"),
    ("languages", "other"), ("interests", "other"), ("volunteering", "other"),
    ("volunteer", "other"), ("leadership", "other"), ("activities", "other"),
    ("honors", "other"), ("courses", "other"), ("training", "other"),
    ("references", "other"),
]


def _looks_like_heading(text: str) -> bool:
    """Short, starts with a capital, no digits or list punctuation, not a sentence."""
    text = text.strip().rstrip(":").strip()
    if not text or len(text) > 40 or "\t" in text or ":" in text or text.endswith("."):
        return False
    if re.search(r"[\d,|@]", text):
        return False
    return len(text.split()) <= 5 and text[0].isupper()


def _known_section(text: str) -> Section | None:
    """The section a heading names. "Experience & Impact" -> experience.

    A word that is also a modifier ("academic", "leadership") only decides when nothing
    else matches: "Academic Projects" -> projects, "Leadership Experience" -> experience,
    but "Academic Background" -> education. Otherwise the earliest match wins."""
    words = " " + " ".join(re.findall(r"[a-z]+", text.lower())) + " "
    matches = [
        (position, phrase in _HEADING_MODIFIERS, section)
        for phrase, section in _SECTION_WORDS
        if (position := words.find(f" {phrase} ")) >= 0
    ]
    if not matches:
        return None
    real = [m for m in matches if not m[1]] or matches
    return min(real, key=lambda m: m[0])[2]


_SECTION_TOKENS = {word for phrase, _ in _SECTION_WORDS for word in phrase.split()}
# Words that can sit next to a section word in a whole-line heading:
# "Professional Experience", "Technical Skills", "Employment History", "Skills & Tools",
# "Research Experience", "Areas of Expertise".
_HEADING_MODIFIERS = {
    "professional", "relevant", "work", "technical", "core", "key", "selected", "personal",
    "academic", "additional", "other", "recent", "industry", "history", "and", "tools",
    "research", "teaching", "internship", "leadership", "military", "programming", "areas",
    "of",
}
# A line ending in one of these is a job title ("Project Manager", "Training Specialist"),
# never a heading, even though it contains a section word.
_JOB_WORDS = {
    "manager", "engineer", "developer", "designer", "analyst", "specialist", "coordinator",
    "advisor", "adviser", "lead", "director", "assistant", "intern", "consultant", "officer",
    "associate", "architect", "administrator", "scientist", "technician", "executive",
    "representative", "supervisor", "head", "owner", "founder", "partner", "trainer",
    "instructor", "teacher", "researcher", "writer", "editor", "strategist", "planner",
    "programmer", "tester", "accountant", "agent", "clerk", "secretary", "president", "vp",
}


def _is_whole_heading(text: str) -> bool:
    """Every word is a section word or a modifier: "Work Experience", "Technical Skills".
    "Experience & Impact" isn't — "impact" is neither."""
    words = re.findall(r"[a-z]+", text.lower())
    return bool(words) and all(w in _SECTION_TOKENS or w in _HEADING_MODIFIERS for w in words)


def _is_job_title(text: str) -> bool:
    words = re.findall(r"[a-z]+", text.lower())
    return bool(words) and words[-1] in _JOB_WORDS


@dataclass
class _Row:
    """One line as read from the file, before ids are given out."""

    text: str
    display: str = ""  # PDF only: text with " | " where icons separated items
    marker: Literal["bullet", "junk"] | None = None  # what the line started with
    look: tuple = ()  # (bold, size): how the line is styled
    heading_style: bool = False  # DOCX "Heading N" style
    # PDF positions (unused for DOCX)
    page: int = 0
    x0: float = 0.0  # where the text starts (after any marker)
    marker_x0: float = 0.0
    x1: float = 0.0
    top: float = 0.0
    bottom: float = 0.0
    size: float = 0.0
    # filled in by _classify
    kind: Kind = "text"
    section: Section = "top"
    first_on_page: bool = False


def _classify(rows: list[_Row]) -> None:
    """Mark headings and give every row its section.

    1. The whole line is a known heading ("Work Experience"): a heading, whatever it looks
       like.
    2. It only contains a section word ("Experience & Impact"), or has no section word at
       all: a heading only with a Word Heading style, or the same look (bold, size) as a
       whole-line heading in this file. Bold alone isn't enough — company names are bold.
    3. It ends in a job word ("Project Manager"): never a heading.
    Headings without a section word only count after the first real heading, so a styled
    name at the top never splits "top". A look shared with ordinary body text proves
    nothing, so it never counts.
    """
    candidates = [
        row for row in rows
        if row.marker is None and _looks_like_heading(row.text) and not _is_job_title(row.text)
    ]
    whole = [r for r in candidates if _known_section(r.text) and _is_whole_heading(r.text)]
    whole_ids = {id(r) for r in whole}
    body = Counter(r.look for r in rows if id(r) not in whole_ids).most_common(1)
    heading_looks = {r.look for r in whole} - ({body[0][0]} if body else set())

    section: Section = "top"
    seen_heading = False
    candidate_ids = {id(row) for row in candidates}
    for row in rows:
        is_heading = False
        if id(row) in candidate_ids:
            known = _known_section(row.text)
            styled = row.heading_style or row.look in heading_looks
            if known and (_is_whole_heading(row.text) or styled):
                section, is_heading, seen_heading = known, True, True
            elif not known and seen_heading and styled:
                section, is_heading = "other", True
        row.section = section
        if is_heading:
            row.kind = "heading"
        elif row.marker == "bullet" or (row.marker == "junk" and section != "top"):
            # A leading icon in the contact block is an icon; elsewhere it's a bullet glyph.
            row.kind = "bullet"


def _to_resume(file_name: str, source: str, rows: list[_Row]) -> Resume:
    lines = [
        Line(id=f"L{n}", section=row.section, kind=row.kind, text=row.text)
        for n, row in enumerate(rows, start=1)
    ]
    return Resume(file_name=file_name, source=source, lines=lines)


# --------------------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------------------

_MIN_PDF_TEXT_CHARS = 150  # below this it's a scan with a few stray characters
_X_TOLERANCE_RATIO = 0.15
_ICON_GAP = "\x00"  # placeholder while building a row: an icon stood between two items


def _is_junk_char(text: str) -> bool:
    return bool(_JUNK_RE.fullmatch(text))


def _visible_chars(line: dict) -> list[dict]:
    """The line's visible characters, each marked with whether a space comes before it.

    The spaces are taken from pdfplumber's own text for the line (its chars list has none),
    so our words always match pdfplumber's words."""
    text, position = line["text"], 0
    visible = []
    after_icon = False
    previous = None
    for char in line["chars"]:
        # pdfplumber lists a multi-letter glyph ("fl", "(cid:215)") once per letter, all
        # pointing at the same char. Count it once.
        if char is previous:
            continue
        previous = char
        glyph = char["text"]
        space_before = False
        while position < len(text) and text[position] == " " and glyph != " ":
            space_before, position = True, position + 1
        if text.startswith(glyph, position):
            position += len(glyph)
        elif _is_junk_char(glyph):
            # Icons may be missing from the line text: don't move past real text.
            if position < len(text) and _is_junk_char(text[position]):
                position += 1
        elif position < len(text) and _LIGATURES.get(text[position]) == glyph:
            position += 1  # "ﬂ" in the text, "fl" in the chars
        if glyph.isspace():
            continue
        if _is_junk_char(glyph):
            after_icon = True  # an icon separates words, like a space
            visible.append({**char, "space_before": space_before, "icon_before": False})
            continue
        visible.append(
            {**char, "space_before": space_before or after_icon, "icon_before": after_icon}
        )
        after_icon = False
    return visible


def _pdf_row(line: dict, page_number: int) -> _Row | None:
    """Build one row from a pdfplumber text line: spaces where pdfplumber puts them, a tab
    for a big gap (company ... dates), and a note of any leading bullet or icon."""
    chars = _visible_chars(line)
    if not chars:
        return None

    marker = None
    marker_x0 = chars[0]["x0"]
    while chars:
        first = chars[0]["text"]
        if _is_junk_char(first):
            marker = marker or "junk"  # an icon, or a bullet from an icon font
        elif first in "•●▪◦‣∙·○■□➢►":
            marker = "bullet"
        elif first in "*-–" and len(chars) > 1 and chars[1]["x0"] - chars[0]["x1"] >= 1:
            marker = "bullet"  # "-", "*", "–" only when a gap follows, not "-5%"
        else:
            break
        chars.pop(0)
    chars = [c for c in chars if not _is_junk_char(c["text"])]
    if not chars:
        return None

    parts: list[str] = []
    for prev, char in zip([None, *chars], chars, strict=False):
        if prev is not None:
            gap = char["x0"] - prev["x1"]
            if gap > 3 * max(prev["size"], char["size"]):
                parts.append("\t")
            elif char["icon_before"]:
                parts.append(_ICON_GAP)
            elif char["space_before"]:
                parts.append(" ")
        parts.append(char["text"])
    raw = "".join(parts)
    text = _clean(raw.replace(_ICON_GAP, " "))
    if not text:
        return None
    # The same text with " | " where an icon separated two items (used by the PDF export
    # for the contact block). A "|" already next to the icon isn't doubled.
    display = re.sub(r"\|(\s*\|)+", "|", _clean(raw.replace(_ICON_GAP, " | ")))

    sizes = sorted(c["size"] for c in chars)
    bold = sum("bold" in c["fontname"].lower() for c in chars) > len(chars) / 2
    size = round(sizes[len(sizes) // 2], 1)
    return _Row(
        text=text, display=display, marker=marker, look=(bold, size), page=page_number,
        x0=chars[0]["x0"], marker_x0=marker_x0, x1=max(c["x1"] for c in chars),
        top=min(c["top"] for c in chars), bottom=max(c["bottom"] for c in chars), size=size,
    )


def _continues(prev: _Row, row: _Row, right_edge: float) -> bool:
    """Is `row` the wrapped second line of `prev`?"""
    if row.marker or row.kind == "heading" or prev.kind == "heading" or row.section == "top":
        return False
    if row.page == prev.page:
        line_height = max(prev.bottom - prev.top, row.bottom - row.top, 1.0)
        if row.top - prev.bottom > 1.5 * line_height:
            return False
    elif not (row.page == prev.page + 1 and row.first_on_page):
        return False

    if prev.kind == "bullet":
        # Wrapped bullet text is indented past the bullet glyph.
        return row.x0 > prev.marker_x0 + 2
    # Plain text: same look and left edge, previous line ran to the right margin, and
    # neither line is a "company <tab> dates" row or a "Label: ..." row.
    return (
        "\t" not in prev.text and "\t" not in row.text
        and not _LABEL_RE.match(row.text)
        and row.look == prev.look
        and abs(row.x0 - prev.x0) <= 2
        and prev.x1 >= right_edge - 2 * prev.size
    )


def _join_wrapped(rows: list[_Row]) -> list[_Row]:
    right_edge = max((r.x1 for r in rows if r.section != "top"), default=0.0)
    joined: list[_Row] = []
    for row in rows:
        if joined and _continues(joined[-1], row, right_edge):
            prev = joined[-1]
            prev.text = f"{prev.text} {row.text}"
            prev.display = f"{prev.display} {row.display}"
            # The joined line now ends where the wrapped part ends.
            prev.page, prev.x1, prev.top, prev.bottom = row.page, row.x1, row.top, row.bottom
            prev.first_on_page = row.first_on_page
            continue
        joined.append(row)
    return joined


def _pdf_rows(data: bytes) -> list[_Row]:
    """Read, classify and join a PDF's rows. Deterministic, so export can re-read the
    original and get the same rows (row n is line Ln)."""
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            rows: list[_Row] = []
            for page in pdf.pages:
                # Some PDFs draw each glyph twice in the same spot to fake bold.
                page = page.dedupe_chars()
                # x_tolerance_ratio: a word gap is judged against the font size, not a fixed
                # 3pt — narrow spaces in small fonts otherwise glue words together.
                text_lines = page.extract_text_lines(
                    return_chars=True, x_tolerance_ratio=_X_TOLERANCE_RATIO
                )
                page_rows = [
                    row for line in text_lines if (row := _pdf_row(line, page.page_number))
                ]
                if page_rows:
                    page_rows[0].first_on_page = True
                rows.extend(page_rows)
    except Exception:
        raise ResumeError(
            "We couldn't open that PDF. It may be damaged — please try another file."
        ) from None

    if sum(len(r.text.replace(" ", "")) for r in rows) < _MIN_PDF_TEXT_CHARS:
        raise ResumeError(
            "We couldn't find text in that PDF. Scanned or image-only resumes can't be "
            "read — please upload a PDF with selectable text, or a .docx."
        )
    _classify(rows)
    return _join_wrapped(rows)


def _parse_pdf(file_name: str, data: bytes) -> Resume:
    return _to_resume(file_name, "pdf", _pdf_rows(data))


# --------------------------------------------------------------------------------------
# DOCX
# --------------------------------------------------------------------------------------


def _docx_paragraphs(doc) -> list[Paragraph]:
    """Every non-blank paragraph in reading order: page headers first (contact details
    often live there), then the body, including table cells and content controls.
    Export walks the file the same way, so the n-th paragraph here is always line n."""
    found: list[Paragraph] = []
    seen_cells = set()

    def walk(element, parent):
        for child in element.iterchildren():
            if child.tag == qn("w:p"):
                paragraph = Paragraph(child, parent)
                if _clean(paragraph.text, strip_marker=True):
                    found.append(paragraph)
            elif child.tag == qn("w:tbl"):
                for row in Table(child, parent).rows:
                    for cell in row.cells:
                        if cell._tc not in seen_cells:  # merged cells repeat
                            seen_cells.add(cell._tc)
                            walk(cell._tc, cell)
            elif child.tag == qn("w:sdt"):
                content = child.find(qn("w:sdtContent"))
                if content is not None:
                    walk(content, parent)

    for section in doc.sections:
        if not section.header.is_linked_to_previous:
            walk(section.header._element, section.header)
    walk(doc.element.body, doc._body)
    return found


def _style_value(style, read):
    """Walk up the style's base styles until one sets the value."""
    while style is not None:
        value = read(style)
        if value is not None:
            return value
        style = style.base_style
    return None


def _docx_look(paragraph: Paragraph) -> tuple:
    runs = [r for r in paragraph.runs if r.text.strip()]
    style_bold = _style_value(paragraph.style, lambda s: s.font.bold)
    bold = bool(runs) and all(r.bold if r.bold is not None else bool(style_bold) for r in runs)
    size = (runs[0].font.size if runs else None) or _style_value(
        paragraph.style, lambda s: s.font.size
    )
    return (bold, size)


def _docx_is_list_item(paragraph: Paragraph) -> bool:
    """Real Word list items: numbering on the paragraph or its style, or a List Bullet /
    List Number style."""
    if paragraph._p.pPr is not None and paragraph._p.pPr.numPr is not None:
        return True
    name = paragraph.style.name if paragraph.style is not None else ""
    if name.startswith(("List Bullet", "List Number")):
        return True
    style = paragraph.style
    while style is not None:
        ppr = style.element.pPr
        if ppr is not None and ppr.numPr is not None:
            return True
        style = style.base_style
    return False


def _parse_docx(file_name: str, data: bytes) -> Resume:
    try:
        doc = Document(io.BytesIO(data))
        paragraphs = _docx_paragraphs(doc)
    except Exception:
        raise ResumeError(
            "We couldn't open that Word file. It may be damaged — please try another file."
        ) from None

    rows = []
    for paragraph in paragraphs:
        typed_bullet = bool(_TYPED_BULLET_RE.match(paragraph.text))
        style_name = paragraph.style.name if paragraph.style is not None else ""
        rows.append(
            _Row(
                text=_clean(paragraph.text, strip_marker=True),
                marker="bullet" if typed_bullet or _docx_is_list_item(paragraph) else None,
                look=_docx_look(paragraph),
                heading_style=style_name.startswith("Heading"),
            )
        )
    if not rows:
        raise ResumeError("We couldn't find any text in that Word file.")
    _classify(rows)
    return _to_resume(file_name, "docx", rows)


# --------------------------------------------------------------------------------------
# Public: parse
# --------------------------------------------------------------------------------------


def parse_resume(file_name: str, data: bytes) -> Resume:
    """Read a .pdf or .docx into a Resume. Raises ResumeError with a user-facing message."""
    extension = file_name.lower().rsplit(".", 1)[-1] if "." in file_name else ""
    if extension == "pdf":
        return _parse_pdf(file_name, data)
    if extension == "docx":
        return _parse_docx(file_name, data)
    raise ResumeError("Please upload a .pdf or .docx resume.")


# --------------------------------------------------------------------------------------
# Public: export
# --------------------------------------------------------------------------------------


def _paragraph_runs(paragraph: Paragraph) -> list:
    """Runs in reading order, including the runs inside hyperlinks — so an edit can
    change text around a link without removing the link."""
    runs = []
    for item in paragraph.iter_inner_content():
        runs.extend(item.runs if hasattr(item, "runs") else [item])
    return runs


def _splice(runs: list, start: int, end: int, text: str) -> None:
    """Replace characters start..end of the paragraph with `text`, touching only the runs
    involved, so formatting stays where it was.

    Which run gets inserted text: the run it lands inside; at a boundary between two runs,
    the following run (so text after a bold "Languages:" label stays plain); at the very
    end, the last run (so ", Docker" appended to a plain list stays plain)."""
    offsets, position = [], 0
    for run in runs:
        offsets.append(position)
        position += len(run.text)

    filled = [n for n, run in enumerate(runs) if run.text]
    target = filled[-1] if filled else 0
    for n in filled:
        if offsets[n] <= start < offsets[n] + len(runs[n].text):
            target = n
            break

    for n, run in enumerate(runs):
        old = run.text
        left = old[: max(0, min(len(old), start - offsets[n]))]
        right = old[max(0, min(len(old), end - offsets[n])):]
        new = left + (text if n == target else "") + right
        if new != old:
            run.text = new


def _edit_paragraph(paragraph: Paragraph, old_text: str, new_text: str) -> None:
    runs = _paragraph_runs(paragraph)
    if not runs:
        paragraph.add_run(new_text)
        return
    raw = "".join(run.text for run in runs)
    current, index, raw_end = _normalize(raw, strip_marker=True)
    if current != old_text:
        raise ValueError("The Word file doesn't match the parsed resume.")

    def raw_position(k: int) -> int:
        return index[k] if k < len(index) else raw_end

    opcodes = SequenceMatcher(None, current, new_text, autojunk=False).get_opcodes()
    for tag, i1, i2, j1, j2 in reversed(opcodes):  # right to left keeps offsets valid
        if tag != "equal":
            _splice(runs, raw_position(i1), raw_position(i2), new_text[j1:j2])


def _export_from_docx(original: bytes, resume: Resume, edits: dict[str, str]) -> bytes:
    doc = Document(io.BytesIO(original))
    paragraphs = _docx_paragraphs(doc)
    if len(paragraphs) != len(resume.lines):
        raise ValueError("The Word file doesn't match the parsed resume.")
    for line, paragraph in zip(resume.lines, paragraphs, strict=True):
        if line.id in edits and _clean(edits[line.id]) != line.text:
            _edit_paragraph(paragraph, line.text, _clean(edits[line.id]))
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _starts_entry(lines: list[Line], n: int) -> bool:
    """The first line of a job, project or degree: a text line in those sections that
    follows a heading or a bullet."""
    line = lines[n]
    return (
        n > 0
        and line.kind == "text"
        and line.section in ("experience", "projects", "education")
        and lines[n - 1].kind in ("heading", "bullet")
    )


# A tab, then a year somewhere after it: "...University\t2016 - 2020", "\tAug 2019 – Present".
_DATE_AFTER_TAB_RE = re.compile(r"\t[^\t]*\b(19|20)\d{2}\b")


def _is_dated_school(line: Line, text: str) -> bool:
    """Every school line in education, not only the first: degrees often follow each
    other with no bullets in between, so "previous line is a bullet" misses them."""
    return (
        line.section == "education" and line.kind == "text"
        and bool(_DATE_AFTER_TAB_RE.search(text))
    )


def _add_runs(paragraph: Paragraph, text: str, bold_part: str = "") -> None:
    """`bold_part` (a prefix of text) in bold, the rest plain."""
    if bold_part:
        paragraph.add_run(bold_part).bold = True
    if text[len(bold_part):]:
        paragraph.add_run(text[len(bold_part):])


def _export_from_lines(resume: Resume, edits: dict[str, str], display: dict[str, str]) -> bytes:
    """A clean, compact Word file for PDF uploads: every line, in the original order.
    `display` gives the contact-block text with " | " where icons separated items."""
    doc = Document()
    section = doc.sections[0]
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Inches(0.6))
    usable_width = section.page_width - section.left_margin - section.right_margin
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")

    first_top = True
    for n, line in enumerate(resume.lines):
        if line.id in edits:
            text = _clean(edits[line.id])
        elif line.section == "top":
            text = display.get(line.id, line.text)
        else:
            text = line.text
        if not text:
            continue
        paragraph = doc.add_paragraph(style="List Bullet" if line.kind == "bullet" else None)
        spacing = paragraph.paragraph_format
        spacing.space_before, spacing.space_after, spacing.line_spacing = Pt(0), Pt(1), 1.0

        if line.section == "top":
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(text)
            if first_top:
                run.bold, run.font.size, first_top = True, Pt(16), False
        elif line.kind == "heading":
            run = paragraph.add_run(text)
            run.bold, run.font.size = True, Pt(12)
            spacing.space_before, spacing.space_after = Pt(6), Pt(2)
        elif _starts_entry(resume.lines, n) or _is_dated_school(line, text):
            _add_runs(paragraph, text, bold_part=text.split("\t")[0])  # dates stay plain
        elif line.section == "skills" and (label := _LABEL_RE.match(text)):
            _add_runs(paragraph, text, bold_part=text[: label.group(0).index(":") + 1])
        else:
            paragraph.add_run(text)

        if "\t" in text:
            # "Company <tab> dates": the dates sit on the right margin.
            spacing.tab_stops.add_tab_stop(usable_width, WD_TAB_ALIGNMENT.RIGHT)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def export_docx(original: bytes, resume: Resume, edits: dict[str, str]) -> bytes:
    """Build the download. `edits` maps a line id to its new text.

    DOCX uploads: the original file, with only the edited characters changed.
    PDF uploads: a clean Word file with every line in order."""
    unknown = set(edits) - {line.id for line in resume.lines}
    if unknown:
        raise ValueError(f"Unknown line ids: {sorted(unknown)}")
    if resume.source == "docx":
        return _export_from_docx(original, resume, edits)
    rows = _pdf_rows(original)
    display = {}
    if len(rows) == len(resume.lines):
        display = {f"L{n}": row.display for n, row in enumerate(rows, start=1)}
    return _export_from_lines(resume, edits, display)


def find_missing_lines(resume: Resume, exported: bytes, edits: dict[str, str]) -> list[str]:
    """Ids of lines whose text (edited text, if edited) isn't a paragraph of the exported
    file. An edit to "" means the line was removed on purpose, so it isn't reported."""
    try:
        paragraphs = _docx_paragraphs(Document(io.BytesIO(exported)))
    except (zipfile.BadZipFile, KeyError, ValueError):
        return [line.id for line in resume.lines]

    def comparable(text: str) -> str:
        # " | " between contact items may be added by the PDF export, so "|" doesn't count.
        text = _clean(text, strip_marker=True).replace("\t", " ")
        return " ".join(word for word in text.split() if word != "|")

    available = Counter(comparable(p.text) for p in paragraphs)
    missing = []
    for line in resume.lines:
        expected = comparable(edits.get(line.id, line.text))
        if not expected:
            continue
        if available[expected] > 0:
            available[expected] -= 1
        else:
            missing.append(line.id)
    return missing
