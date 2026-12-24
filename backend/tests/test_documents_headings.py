import io
import os
import sys
import unittest

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt

# Ensure backend root is on sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.article_processor import _clean_article_body_html
from services.documents import _extract_html_from_docx
from services.seo_optimizer import format_blog_headings


def _set_outline_lvl(para, val: int) -> None:
    p_pr = para._element.get_or_add_pPr()
    out = OxmlElement("w:outlineLvl")
    out.set(qn("w:val"), str(val))
    p_pr.append(out)


def _ensure_numbering_part(doc: Document) -> None:
    """Attach bullet (numId=1) and decimal numbered (numId=2) definitions if not present."""
    try:
        numbering_part = doc.part.numbering_part
        root = numbering_part.numbering_definitions._numbering
    except NotImplementedError:
        # Force creation via List Bullet style if numbering part does not exist yet
        tmp = doc.add_paragraph("tmp", style="List Bullet")
        tmp._element.getparent().remove(tmp._element)
        numbering_part = doc.part.numbering_part
        root = numbering_part.numbering_definitions._numbering

    numbering_xml = f"""
    <w:numbering {nsdecls("w")}>
      <w:abstractNum w:abstractNumId="10">
        <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/></w:lvl>
        <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="◦"/></w:lvl>
      </w:abstractNum>
      <w:abstractNum w:abstractNumId="11">
        <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>
        <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/><w:lvlText w:val="%2)"/></w:lvl>
      </w:abstractNum>
      <w:num w:numId="100"><w:abstractNumId w:val="10"/></w:num>
      <w:num w:numId="101"><w:abstractNumId w:val="11"/></w:num>
    </w:numbering>
    """
    parsed = parse_xml(numbering_xml)
    for child in list(parsed):
        root.append(child)


def _set_num_pr(para, num_id: int, ilvl: int = 0) -> None:
    p_pr = para._element.get_or_add_pPr()
    num_pr = OxmlElement("w:numPr")
    ilvl_el = OxmlElement("w:ilvl")
    ilvl_el.set(qn("w:val"), str(ilvl))
    nid_el = OxmlElement("w:numId")
    nid_el.set(qn("w:val"), str(num_id))
    num_pr.append(ilvl_el)
    num_pr.append(nid_el)
    p_pr.append(num_pr)


def _add_hyperlink(para, url: str, text: str) -> None:
    part = para.part
    r_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hl = parse_xml(
        f'<w:hyperlink {nsdecls("w")} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="{r_id}">'
        f"<w:r><w:t>{text}</w:t></w:r></w:hyperlink>"
    )
    para._element.append(hl)


def _to_bytes(doc: Document) -> bytes:
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class TestDocxHeadingAndListExtraction(unittest.TestCase):
    def test_polluted_outline_lvl_on_normal_paragraphs_and_lists_never_becomes_headings(self):
        doc = Document()
        _ensure_numbering_part(doc)

        # Genuine document H1 title via Normal + bold + outlineLvl=0
        p_h1 = doc.add_paragraph()
        r_h1 = p_h1.add_run("Free Video Templates for YouTube: When It Helps")
        r_h1.bold = True
        r_h1.font.size = Pt(12)
        _set_outline_lvl(p_h1, 0)

        # Normal paragraph with polluted outlineLvl=1 (must stay <p>)
        p_intro = doc.add_paragraph()
        r_intro = p_intro.add_run(
            "The most attractive design isn’t always the right choice. "
            "Your template should support your content, not distract from it. "
            "Before choosing one, consider these five factors:"
        )
        r_intro.bold = False
        _set_outline_lvl(p_intro, 1)

        # Bullet list with List Paragraph + numPr + polluted outlineLvl=1 (must stay <ul><li>)
        bullets = [
            ("Channel style:", " Does the design suit your channel’s personality and topic?"),
            ("Video format:", " Is it made for horizontal videos or vertical Shorts?"),
            ("Customisation:", " Can you change the text, colours, fonts and graphics?"),
        ]
        for label, rest in bullets:
            li = doc.add_paragraph(style="List Paragraph")
            rb = li.add_run(label)
            rb.bold = True
            li.add_run(rest)
            _set_num_pr(li, num_id=100, ilvl=0)
            _set_outline_lvl(li, 1)

        # Callout bold line ending with period + polluted outlineLvl=1 (must stay <p><strong>...</strong></p>)
        p_note = doc.add_paragraph()
        r_note = p_note.add_run("Important Reminder: Free and paid templates may differ in licensing terms.")
        r_note.bold = True
        _set_outline_lvl(p_note, 1)

        # Genuine section H2 using Normal + bold + outlineLvl=1 (like Part 4)
        p_h2 = doc.add_paragraph()
        r_h2 = p_h2.add_run("Part 4: Where to Find Free Video Template Downloads for YouTube")
        r_h2.bold = True
        _set_outline_lvl(p_h2, 1)

        # Normal body paragraph with hyperlink + polluted outlineLvl=1 (must stay <p> with <a>)
        p_link = doc.add_paragraph()
        p_link.add_run("You can browse ")
        _add_hyperlink(p_link, "https://example.com/templates", "free video templates")
        p_link.add_run(" before publishing your next upload.")
        _set_outline_lvl(p_link, 1)

        raw_html = _extract_html_from_docx(_to_bytes(doc))
        cleaned = _clean_article_body_html(raw_html, "Free Video Templates for YouTube: When It Helps")
        formatted, _ = format_blog_headings(cleaned)

        # Verify genuine H2 became bold Title Case (and kept "It" not "IT" if applicable)
        self.assertIn(
            "<h2><strong>Part 4: Where To Find Free Video Template Downloads For YouTube</strong></h2>",
            formatted,
        )
        # Normal intro paragraph must stay <p>, preserve lowercase "it", and NOT become heading or all-bold
        self.assertIn(
            "<p>The most attractive design isn’t always the right choice. "
            "Your template should support your content, not distract from it. "
            "Before choosing one, consider these five factors:</p>",
            formatted,
        )
        # Bullet list items must stay inside <ul><li>...</li></ul> with bold label preserved, never <h2>
        self.assertIn("<ul>", formatted)
        self.assertIn("<li><strong>Channel style:</strong> Does the design suit your channel’s personality and topic?</li>", formatted)
        self.assertIn("<li><strong>Video format:</strong> Is it made for horizontal videos or vertical Shorts?</li>", formatted)
        self.assertIn("<li><strong>Customisation:</strong> Can you change the text, colours, fonts and graphics?</li>", formatted)
        self.assertIn("</ul>", formatted)
        self.assertNotIn("<h2><strong>Channel", formatted)
        self.assertNotIn("<h2><strong>The Most Attractive", formatted)
        # Bold callout paragraph stays <p><strong>...</strong></p>
        self.assertIn("<p><strong>Important Reminder: Free and paid templates may differ in licensing terms.</strong></p>", formatted)
        # Hyperlink paragraph stays <p> with exact anchor preserved
        self.assertIn('<a href="https://example.com/templates">free video templates</a>', formatted)

    def test_genuine_heading_1_2_3_and_bold_normal_paragraph(self):
        doc = Document()
        h1 = doc.add_heading("best ai answering services when it matters", level=1)
        self.assertEqual(h1.style.name, "Heading 1")
        doc.add_heading("how it works for growing IT teams", level=2)
        doc.add_heading("step 1: compare call handling options", level=3)

        # Normal bold paragraph (NO Heading style, NO outlineLvl) must NOT become a heading
        p_bold = doc.add_paragraph()
        r = p_bold.add_run("Part 3: How to Choose the Right Option")
        r.bold = True

        p_body = doc.add_paragraph("Regular body text remains unchanged.")

        raw_html = _extract_html_from_docx(_to_bytes(doc))
        formatted, _ = format_blog_headings(raw_html)

        self.assertIn("<h1><strong>Best AI Answering Services When It Matters</strong></h1>", formatted)
        self.assertIn("<h2><strong>How It Works For Growing IT Teams</strong></h2>", formatted)
        self.assertIn("<h3><strong>Step 1: Compare Call Handling Options</strong></h3>", formatted)
        self.assertIn("<p><strong>Part 3: How to Choose the Right Option</strong></p>", formatted)
        self.assertIn("<p>Regular body text remains unchanged.</p>", formatted)

    def test_numbered_and_nested_lists_with_polluted_outline_preserve_structure(self):
        doc = Document()
        _ensure_numbering_part(doc)

        doc.add_heading("workflow overview", level=2)

        step1 = doc.add_paragraph("Choose the right template for your video.")
        _set_num_pr(step1, num_id=101, ilvl=0)
        _set_outline_lvl(step1, 1)

        sub_a = doc.add_paragraph("Check vertical layout.")
        _set_num_pr(sub_a, num_id=100, ilvl=1)
        _set_outline_lvl(sub_a, 2)

        sub_b = doc.add_paragraph("Confirm colour palette.")
        _set_num_pr(sub_b, num_id=100, ilvl=1)
        _set_outline_lvl(sub_b, 2)

        step2 = doc.add_paragraph("Export and preview.")
        _set_num_pr(step2, num_id=101, ilvl=0)
        _set_outline_lvl(step2, 1)

        raw_html = _extract_html_from_docx(_to_bytes(doc))
        cleaned = _clean_article_body_html(raw_html, "Other Title")
        formatted, _ = format_blog_headings(cleaned)

        self.assertIn("<h2><strong>Workflow Overview</strong></h2>", formatted)
        self.assertIn("<ol>", formatted)
        self.assertIn("</ol>", formatted)
        self.assertIn("<ul>", formatted)
        self.assertIn("<li>Choose the right template for your video.", formatted)
        self.assertIn("<li>Check vertical layout.</li>", formatted)
        self.assertIn("<li>Confirm colour palette.</li>", formatted)
        self.assertIn("<li>Export and preview.</li>", formatted)
        # Verify order and nested structure survived _clean_article_body_html intact
        idx1 = formatted.index("Choose the right template")
        idx_a = formatted.index("Check vertical layout")
        idx2 = formatted.index("Export and preview")
        self.assertLess(idx1, idx_a)
        self.assertLess(idx_a, idx2)
        self.assertEqual(formatted.count("<h2"), 1)


if __name__ == "__main__":
    unittest.main()
