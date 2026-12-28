"""Tests for app/resume_model.py: every line read, nothing lost on the way back out.

Fixtures are the made-up resumes in tests/fixtures/test-pairs. The optional private test
uses the first PDF in tests/private/ (gitignored) and only checks shapes, never content.
"""

import io
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

import pdfplumber
import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from resume_model import (
    Line,
    Resume,
    ResumeError,
    _continues,
    _docx_paragraphs,
    _export_from_lines,
    _join_wrapped,
    _Row,
    export_docx,
    find_missing_lines,
    parse_resume,
)

PAIRS = Path(__file__).parent / "fixtures" / "test-pairs"
RESUMES = [
    "pair2_backend_resume.pdf",
    "pair3_data_analyst_resume.docx",
    "pair4_ml_engineer_resume.pdf",
    "pair5_test_engineer_resume.docx",
    "pair6_poor_fit_resume.docx",
]
PRIVATE_PDFS = sorted((Path(__file__).parent / "private").glob("*.pdf"))


def _load(name: str):
    data = (PAIRS / name).read_bytes()
    return data, parse_resume(name, data)


def _docx_bytes(doc) -> bytes:
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _exported_texts(exported: bytes) -> list[str]:
    return [p.text for p in _docx_paragraphs(Document(io.BytesIO(exported)))]


def _line(resume, text_start: str):
    return next(line for line in resume.lines if line.text.startswith(text_start))


# --------------------------------------------------------------------------------------
# Nothing lost
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", RESUMES)
def test_export_without_edits_keeps_every_line(name):
    data, resume = _load(name)
    exported = export_docx(data, resume, {})
    assert find_missing_lines(resume, exported, {}) == []


_WORD_JUNK = re.compile(r"\(cid:\d+\)|[\ufffd\ue000-\uf8ff\u200b]")
_MARKERS = set("•●▪◦‣∙·○■□➢►*-–")


def _words(text: str) -> Counter:
    """Words for comparison: icon junk, bullet markers and spacing ignored."""
    text = _WORD_JUNK.sub(" ", text)
    for ligature, letters in {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"}.items():
        text = text.replace(ligature, letters)
    return Counter(w for w in text.split() if not set(w) <= _MARKERS)


def _original_words(name: str, data: bytes) -> Counter:
    """Read the file a different way from resume_model, so a line the parser skips shows
    up as a difference."""
    if name.endswith(".pdf"):
        # Same word-gap rule as the parser (relative to font size), so narrow spaces in
        # small fonts split words here too — the default 3pt rule would glue them on both
        # sides and hide the bug.
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            words = [
                w["text"] for page in pdf.pages
                for w in page.extract_words(x_tolerance_ratio=0.15)
            ]
        return _words(" ".join(words))
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    words = Counter()
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        parts = [n for n in package.namelist() if re.match(r"word/(document|header\d*)\.xml$", n)]
        for part in parts:
            for paragraph in ElementTree.fromstring(package.read(part)).iter(f"{w}p"):
                pieces = []
                for node in paragraph.iter():
                    if node.tag == f"{w}t":
                        pieces.append(node.text or "")
                    elif node.tag in (f"{w}tab", f"{w}br"):
                        pieces.append(" ")
                words += _words("".join(pieces))
    return words


@pytest.mark.parametrize(
    "path", [PAIRS / n for n in RESUMES] + PRIVATE_PDFS, ids=lambda p: p.stem[:20]
)
def test_every_word_of_the_original_is_in_the_lines(path):
    data = path.read_bytes()
    resume = parse_resume(path.name, data)
    from_lines = _words(" ".join(line.text for line in resume.lines))
    original = _original_words(path.name, data)
    # Counts only, so a failure never prints resume words.
    lost = sum((original - from_lines).values())
    extra = sum((from_lines - original).values())
    assert (lost, extra) == (0, 0), f"{lost} words lost, {extra} words added while reading"


PDFS = [PAIRS / n for n in RESUMES if n.endswith(".pdf")] + PRIVATE_PDFS


@pytest.mark.parametrize("path", PDFS, ids=lambda p: p.stem[:20])
def test_no_glued_words_in_pdfs(path):
    """A word over 22 letters is almost always two words glued together. URLs, emails and
    hyphenated compounds are allowed."""
    resume = parse_resume(path.name, path.read_bytes())
    glued = [
        word for line in resume.lines for word in line.text.split()
        if len(word) > 22 and not any(c in word for c in "/.@-")
    ]
    assert len(glued) == 0, f"{len(glued)} glued words"  # count only: no resume text


def test_find_missing_lines_catches_a_removed_line():
    data, resume = _load("pair6_poor_fit_resume.docx")
    doc = Document(io.BytesIO(export_docx(data, resume, {})))
    target = _line(resume, "Wrote product descriptions")
    paragraph = next(p for p in doc.paragraphs if p.text.startswith("Wrote product"))
    paragraph._p.getparent().remove(paragraph._p)

    assert find_missing_lines(resume, _docx_bytes(doc), {}) == [target.id]


# --------------------------------------------------------------------------------------
# Reading: the confirmed bugs
# --------------------------------------------------------------------------------------


def test_pair2_wrapped_bullets_are_whole_and_contact_lines_kept():
    _, resume = _load("pair2_backend_resume.pdf")
    bullets = [line for line in resume.lines if line.kind == "bullet"]
    assert len(bullets) == 5
    assert bullets[0].text.endswith("and replaced a manual phone call process")
    assert bullets[1].text.endswith("duplicate records before they are saved")

    top = [line.text for line in resume.lines if line.section == "top"]
    assert "linkedin.com/in/example-maya | github.com/example-maya" in top
    assert any("@" in text for text in top)


def test_pdf_right_aligned_dates_become_one_tab():
    _, resume = _load("pair2_backend_resume.pdf")
    assert _line(resume, "Software Developer").text == (
        "Software Developer, Northgate Health\tMar 2022 - Present"
    )


def test_docx_tabs_are_kept():
    _, resume = _load("pair3_data_analyst_resume.docx")
    assert _line(resume, "Data Analyst").text == (
        "Data Analyst, Peachtree Logistics\tJan 2021 - Present"
    )


def test_pair3_experience_and_impact_is_an_experience_heading():
    _, resume = _load("pair3_data_analyst_resume.docx")
    heading = _line(resume, "Experience & Impact")
    assert (heading.kind, heading.section) == ("heading", "experience")
    assert _line(resume, "Assisted the operations").section == "experience"


def test_pair5_skills_written_as_bullets_are_in_skills():
    _, resume = _load("pair5_test_engineer_resume.docx")
    skills = [line for line in resume.lines if line.section == "skills" and line.kind != "heading"]
    assert [line.text for line in skills] == [
        "Selenium, Java, Jira, Postman",
        "Manual testing, regression testing",
    ]
    assert all(line.kind == "bullet" for line in skills)


def test_pair6_university_is_whole_in_the_export():
    data, resume = _load("pair6_poor_fit_resume.docx")
    exported = _exported_texts(export_docx(data, resume, {}))
    assert any("Portland State University" in text for text in exported)


def test_bold_company_line_stays_in_experience():
    doc = Document()
    heading = doc.add_paragraph()
    heading.add_run("Experience").bold = True
    heading.runs[0].font.size = Pt(13)
    doc.add_paragraph().add_run("Acme Corp").bold = True  # bold, normal size
    doc.add_paragraph("Built the billing service in Go", style="List Bullet")
    hackathons = doc.add_paragraph()
    hackathons.add_run("Hackathons").bold = True  # unknown word, same look as a heading
    hackathons.runs[0].font.size = Pt(13)
    doc.add_paragraph("Won first place at a city hackathon")
    doc.add_paragraph("Open Source", style="Heading 2")  # unknown word, Heading style

    resume = parse_resume("built.docx", _docx_bytes(doc))
    acme = _line(resume, "Acme Corp")
    assert (acme.section, acme.kind) == ("experience", "text")
    assert (_line(resume, "Hackathons").kind, _line(resume, "Hackathons").section) == (
        "heading",
        "other",
    )
    assert _line(resume, "Open Source").kind == "heading"


JOB_TITLES = [
    "Project Manager",
    "Education Coordinator",
    "Training Specialist",
    "Customer Experience Designer",
]


@pytest.mark.parametrize("bold", [False, True], ids=["plain", "bold"])
def test_job_titles_with_section_words_are_not_headings(bold):
    doc = Document()
    heading = doc.add_paragraph()
    heading.add_run("Experience").bold = True
    heading.runs[0].font.size = Pt(13)
    for title in JOB_TITLES:
        doc.add_paragraph().add_run(title).bold = bold
        doc.add_paragraph(f"Delivered results as {title.lower()}", style="List Bullet")
    education = doc.add_paragraph()
    education.add_run("Education").bold = True
    education.runs[0].font.size = Pt(13)
    doc.add_paragraph("B.A. History, Example College")

    resume = parse_resume("titles.docx", _docx_bytes(doc))
    for title in JOB_TITLES:
        line = _line(resume, title)
        assert (line.kind, line.section) == ("text", "experience"), title
        bullet = _line(resume, f"Delivered results as {title.lower()}")
        assert bullet.section == "experience", title
    education_heading = next(line for line in resume.lines if line.text == "Education")
    assert education_heading.kind == "heading"
    assert _line(resume, "B.A. History").section == "education"


@pytest.mark.parametrize(
    ("heading", "section"),
    [
        ("Academic Projects", "projects"),
        ("Research Experience", "experience"),
        ("Teaching Experience", "experience"),
        ("Internship Experience", "experience"),
        ("Leadership Experience", "experience"),
        ("Military Experience", "experience"),
        ("Areas of Expertise", "skills"),
        ("Programming Languages", "skills"),
    ],
)
def test_whole_line_headings_with_modifiers_work_in_plain_text(heading, section):
    doc = Document()
    doc.add_paragraph("Summary")
    doc.add_paragraph("Engineer who builds things.")
    doc.add_paragraph(heading)  # plain text: no bold, no Heading style
    doc.add_paragraph("Something under the heading")
    resume = parse_resume("modifiers.docx", _docx_bytes(doc))

    line = next(line for line in resume.lines if line.text == heading)
    assert (line.kind, line.section) == ("heading", section)
    assert _line(resume, "Something under").section == section


def test_academic_background_is_still_education():
    doc = Document()
    for text in ("Experience", "Academic Background"):
        paragraph = doc.add_paragraph()
        paragraph.add_run(text).bold = True
        paragraph.runs[0].font.size = Pt(13)
        doc.add_paragraph("B.S. Physics, Example University")
    resume = parse_resume("background.docx", _docx_bytes(doc))
    line = _line(resume, "Academic Background")
    assert (line.kind, line.section) == ("heading", "education")


def test_partial_heading_needs_a_heading_look():
    """"Experience & Impact" only contains a section word: plain, it's just text; with the
    look of the file's other headings (pair3), it's a heading."""
    doc = Document()
    doc.add_paragraph().add_run("Skills").bold = True
    doc.paragraphs[0].runs[0].font.size = Pt(13)
    doc.add_paragraph("Python, SQL")
    doc.add_paragraph("Experience & Impact")  # plain body look
    resume = parse_resume("partial.docx", _docx_bytes(doc))
    assert _line(resume, "Experience & Impact").kind == "text"


def test_typed_bullets_are_bullets_and_keep_their_marker_on_export():
    doc = Document()
    doc.add_paragraph("Experience")
    doc.add_paragraph("• Built the billing service")
    data = _docx_bytes(doc)
    resume = parse_resume("typed.docx", data)

    bullet = _line(resume, "Built the billing")
    assert (bullet.kind, bullet.text) == ("bullet", "Built the billing service")

    exported = export_docx(data, resume, {bullet.id: "Built the billing service in Go"})
    assert "• Built the billing service in Go" in _exported_texts(exported)


def test_bullet_wrapped_across_a_page_break_is_joined():
    def row(text, page, top, x0, marker=None, first=False):
        r = _Row(text=text, marker=marker, look=(False, 10.0), page=page, x0=x0,
                 marker_x0=x0 - 9, x1=500, top=top, bottom=top + 10, size=10.0)
        r.section, r.kind, r.first_on_page = "experience", "bullet" if marker else "text", first
        return r

    rows = [
        row("Built a data pipeline that loads", page=1, top=760, x0=53, marker="bullet"),
        row("invoices every night", page=2, top=40, x0=53, first=True),
    ]
    joined = _join_wrapped(rows)
    assert [r.text for r in joined] == ["Built a data pipeline that loads invoices every night"]


def test_plain_lines_never_join_into_a_label_or_after_a_tab():
    prev = _Row(text="Languages: Python, Go, TypeScript, JavaScript, SQL, Bash, and more",
                look=(False, 10.0), page=1, x0=29, x1=580, top=100, bottom=110, size=10.0)
    label = _Row(text="RAG & Retrieval: LangChain, pgvector", look=(False, 10.0), page=1,
                 x0=29, x1=400, top=112, bottom=122, size=10.0)
    for r in (prev, label):
        r.section = "skills"
    assert not _continues(prev, label, right_edge=582)

    dated = _Row(text="Acme Corp\tJan 2020 - Present", look=(False, 10.0), page=1,
                 x0=29, x1=582, top=100, bottom=110, size=10.0, section="experience")
    title = _Row(text="Senior Engineer", look=(False, 10.0), page=1, x0=29, x1=120,
                 top=112, bottom=122, size=10.0, section="experience")
    assert not _continues(dated, title, right_edge=582)


# --------------------------------------------------------------------------------------
# Editing a DOCX
# --------------------------------------------------------------------------------------


def _paragraph_xml(data: bytes) -> list[str]:
    return [p._p.xml for p in _docx_paragraphs(Document(io.BytesIO(data)))]


def _char_bold(paragraph) -> list[tuple[str, bool]]:
    return [(ch, bool(run.bold)) for run in paragraph.runs for ch in run.text]


def test_editing_one_docx_bullet_changes_only_that_paragraph():
    data, resume = _load("pair3_data_analyst_resume.docx")
    bullet = _line(resume, "Assisted the operations")
    exported = export_docx(
        data, resume, {bullet.id: bullet.text.replace("in Python", "in Python and Snowflake")}
    )

    before, after = _paragraph_xml(data), _paragraph_xml(exported)
    changed = [n for n, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
    position = resume.lines.index(bullet)
    assert changed == [position]
    assert _exported_texts(exported)[position].endswith("in Python and Snowflake")


def test_adding_a_skill_to_pair3_skills_line_keeps_formatting():
    data, resume = _load("pair3_data_analyst_resume.docx")
    skills = _line(resume, "SQL, Python, Power BI")
    exported = export_docx(data, resume, {skills.id: skills.text + ", Snowflake"})

    original = next(p for p in Document(io.BytesIO(data)).paragraphs if p.text == skills.text)
    edited = next(
        p for p in Document(io.BytesIO(exported)).paragraphs if p.text.startswith(skills.text)
    )
    assert edited.text == "SQL, Python, Power BI, Excel, Snowflake"
    old_bold = _char_bold(original)
    assert _char_bold(edited)[: len(old_bold)] == old_bold
    assert all(not bold for _, bold in _char_bold(edited)[len(old_bold):])


def test_bold_label_stays_bold_and_values_stay_plain():
    doc = Document()
    doc.add_paragraph("Skills")
    paragraph = doc.add_paragraph()
    paragraph.add_run("Languages:").bold = True
    paragraph.add_run(" Python, SQL")
    data = _docx_bytes(doc)
    resume = parse_resume("label.docx", data)
    line = _line(resume, "Languages:")

    for new_text in ("Languages: Python, SQL, Go", "Languages: Go, Python, SQL"):
        exported = export_docx(data, resume, {line.id: new_text})
        edited = next(p for p in Document(io.BytesIO(exported)).paragraphs if p.text == new_text)
        bold = _char_bold(edited)
        assert all(b for _, b in bold[: len("Languages:")]), new_text
        assert not any(b for _, b in bold[len("Languages:"):]), new_text


def test_edit_never_loses_hyperlink_text():
    doc = Document()
    doc.add_paragraph("Projects")
    paragraph = doc.add_paragraph()
    paragraph.add_run("Portfolio: ")
    rel_id = doc.part.relate_to(
        "https://example.dev", RELATIONSHIP_TYPE.HYPERLINK, is_external=True
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rel_id)
    link_run = OxmlElement("w:r")
    link_text = OxmlElement("w:t")
    link_text.text = "example.dev"
    link_run.append(link_text)
    link.append(link_run)
    paragraph._p.append(link)
    paragraph.add_run(" (updated)")
    data = _docx_bytes(doc)
    resume = parse_resume("link.docx", data)
    line = _line(resume, "Portfolio:")
    assert line.text == "Portfolio: example.dev (updated)"

    exported = export_docx(data, resume, {line.id: "Portfolio: example.dev (2026)"})
    edited = next(
        p for p in Document(io.BytesIO(exported)).paragraphs if p.text.startswith("Portfolio")
    )
    assert edited.text == "Portfolio: example.dev (2026)"
    links = edited._p.findall(qn("w:hyperlink"))
    assert len(links) == 1 and "".join(t.text for t in links[0].iter(qn("w:t"))) == "example.dev"


def test_pdf_export_applies_edits_in_original_order():
    data, resume = _load("pair2_backend_resume.pdf")
    bullet = _line(resume, "Helped the platform team")
    new_text = bullet.text.replace("set up GitHub Actions", "set up CI/CD with GitHub Actions")
    exported = export_docx(data, resume, {bullet.id: new_text})

    edits = {bullet.id: new_text}
    assert find_missing_lines(resume, exported, edits) == []
    texts = _exported_texts(exported)
    assert texts.index(new_text) == resume.lines.index(bullet)
    assert texts[0] == "Maya Torres"


def _paragraph_starting(exported: bytes, start: str):
    doc = Document(io.BytesIO(exported))
    return next(p for p in doc.paragraphs if p.text.startswith(start))


def test_pdf_export_layout():
    data, resume = _load("pair2_backend_resume.pdf")
    exported = export_docx(data, resume, {})
    doc = Document(io.BytesIO(exported))

    section = doc.sections[0]
    assert all(
        abs(getattr(section, side).inches - 0.6) < 0.01
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin")
    )
    normal = doc.styles["Normal"]
    assert (normal.font.name, normal.font.size) == ("Calibri", Pt(10.5))
    for paragraph in doc.paragraphs:
        assert paragraph.paragraph_format.line_spacing == 1.0
        assert paragraph.paragraph_format.space_after <= Pt(2)

    # First line of each job: title and company bold, dates plain, on a right tab stop.
    job = _paragraph_starting(exported, "Software Developer")
    assert [(r.text, bool(r.bold)) for r in job.runs] == [
        ("Software Developer, Northgate Health", True),
        ("\tMar 2022 - Present", False),
    ]
    assert len(job.paragraph_format.tab_stops) == 1
    degree = _paragraph_starting(exported, "B.S. Computer Science")
    assert degree.runs[0].bold and not degree.runs[-1].bold

    # Skills label bold, values plain.
    skills = _paragraph_starting(exported, "Languages:")
    assert [(r.text, bool(r.bold)) for r in skills.runs] == [
        ("Languages:", True),
        (" JavaScript, TypeScript, Python", False),
    ]
    # Bullets aren't bolded as job lines.
    bullet = _paragraph_starting(exported, "Built JavaScript services")
    assert not any(r.bold for r in bullet.runs)
    assert _paragraph_starting(exported, "Maya Torres").alignment == 1  # centered


def test_pdf_export_bolds_every_dated_school():
    lines = [
        Line(id="L1", section="top", kind="text", text="Sam Rivers"),
        Line(id="L2", section="education", kind="heading", text="Education"),
        Line(id="L3", section="education", kind="text",
             text="M.S. Computer Science, Lakeview University\tAug 2021 – May 2023"),
        Line(id="L4", section="education", kind="text",
             text="B.S. Mathematics, Riverbend College\t2016 - 2020"),
        Line(id="L5", section="education", kind="text", text="Dean's list, four semesters"),
    ]
    resume = Resume(file_name="schools.pdf", source="pdf", lines=lines)
    exported = _export_from_lines(resume, {}, {})

    for school, dates in (
        ("M.S. Computer Science, Lakeview University", "\tAug 2021 – May 2023"),
        ("B.S. Mathematics, Riverbend College", "\t2016 - 2020"),
    ):
        paragraph = _paragraph_starting(exported, school)
        assert [(r.text, bool(r.bold)) for r in paragraph.runs] == [(school, True), (dates, False)]
    # A line with no dates after a tab isn't a school line.
    assert not any(r.bold for r in _paragraph_starting(exported, "Dean's list").runs)


# --------------------------------------------------------------------------------------
# Bad files
# --------------------------------------------------------------------------------------


def _tiny_pdf(text: str) -> bytes:
    """A real one-page PDF with only `text` on it — what a scan with a stray caption looks
    like to a text extractor."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("broken.pdf", b"%PDF-1.4 this is not really a pdf"),
        ("broken.docx", b"PK\x03\x04 not really a zip"),
        ("notes.txt", b"plain text"),
        ("scan.pdf", _tiny_pdf("Page 1 of 1")),
    ],
)
def test_unreadable_files_raise_resume_error(name, data):
    with pytest.raises(ResumeError):
        parse_resume(name, data)


# --------------------------------------------------------------------------------------
# Optional: your own resume (tests/private/, gitignored). Checks shapes only.
# --------------------------------------------------------------------------------------


@pytest.mark.skipif(not PRIVATE_PDFS, reason="no PDF in tests/private/")
def test_private_resume():
    data = PRIVATE_PDFS[0].read_bytes()
    resume = parse_resume(PRIVATE_PDFS[0].name, data)
    lines = resume.lines

    top = [line for line in lines if line.section == "top"]
    assert len(top) >= 2 and any("@" in line.text for line in top), "contact details lost"
    assert any("ICFAI University" in line.text for line in lines), "university name split"

    headings = [line.section for line in lines if line.kind == "heading"]
    assert headings.index("skills") < headings.index("experience"), "sections reordered"

    label = re.compile(r"(?:^|\s)[A-Z][A-Za-z0-9 &/+.()'-]{0,40}:(?:\s|$)")
    skills = [line for line in lines if line.section == "skills" and line.kind == "text"]
    assert skills and all(len(label.findall(line.text)) == 1 for line in skills), (
        "skills lines were joined"
    )
    experience = [line for line in lines if line.section == "experience" and line.kind == "text"]
    assert all(line.text.count("\t") <= 1 for line in experience), (
        "company and job title lines were joined"
    )

    exported = export_docx(data, resume, {})
    assert find_missing_lines(resume, exported, {}) == []
    texts = _exported_texts(exported)
    assert any("ICFAI University" in text for text in texts)
    # Icons between contact items became " | ".
    contact = [t for t in texts[: len(top)] if "@" in t]
    assert contact and " | " in contact[0], "contact items not separated"
