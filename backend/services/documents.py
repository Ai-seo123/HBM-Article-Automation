import io
import logging
import os
import re
from typing import Optional
import httpx

log = logging.getLogger(__name__)
_USER_AGENT = 'HBM Article Automation (espial.contact@gmail.com)'



async def _download_basecamp_file(url: str, access_token: str) -> bytes:
    """
    Download a file from Basecamp using the API/auth hop pattern.
    1. Hit the API URL with the OAuth token (returns 302).
    2. Follow the 302 redirect to the signed storage URL without the OAuth token.
    """
    if not access_token or str(access_token).strip() in ("", "None"):
        raise ValueError("Basecamp access token is required for attachment download. Please connect or refresh Basecamp.")

    # The URL parsed from HTML is often the web UI URL. 
    # We must hit the API domain to use our OAuth token.
    if "storage.app.basecamp.com" in url:
        url = url.replace("storage.app.basecamp.com", "3.basecampapi.com")

    headers = {
        'Authorization': f'Bearer {access_token.strip()}',
        'User-Agent': _USER_AGENT,
        'Accept': '*/*',
    }
    async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
        try:
            # Step 1: Authenticated hop
            log.info("Requesting attachment download from Basecamp API: url=%s (authenticated hop)", url)
            resp = await client.get(url, headers=headers)
            log.info("Basecamp API responded with status %s", resp.status_code)
            if resp.status_code in (301, 302, 303, 307, 308):
                # Step 2: Unauthenticated hop to signed storage URL
                redirect_url = resp.headers.get('Location')
                if not redirect_url:
                    raise RuntimeError(f"Basecamp returned redirect status {resp.status_code} without Location header.")
                log.info("Following redirect to storage backend (unauthenticated hop)")
                resp2 = await client.get(redirect_url, follow_redirects=True)
                log.info("Storage backend responded with status %s, content length %s bytes", resp2.status_code, len(resp2.content))
                resp2.raise_for_status()
                return resp2.content
            resp.raise_for_status()
            return resp.content
        except httpx.HTTPStatusError as exc:
            log.error('Attachment download failed: HTTP %s for %s. Response preview: %s', exc.response.status_code, url, exc.response.text[:200] if exc.response.text else 'None')
            raise RuntimeError(
                f'Basecamp returned HTTP {exc.response.status_code} when downloading attachment.'
            ) from exc
        except httpx.RequestError as exc:
            log.error('Attachment download request error: %s', exc)
            raise RuntimeError('Network error while downloading attachment from Basecamp.') from exc
    return resp.content


def _extract_text_from_docx(file_bytes: bytes) -> str:
    """Extract plain text from DOCX (used for AI processing / duplicate check title)."""
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError('python-docx is not installed. Add it to requirements.txt.') from exc
    try:
        doc = Document(io.BytesIO(file_bytes))
    except Exception as exc:
        log.error('Failed to open DOCX: %s', exc)
        raise ValueError(f'Could not open DOCX file: {exc}') from exc
    parts: list[str] = []
    for para in doc.paragraphs:
        text = para.text.strip()
        if text:
            parts.append(text)
    for table in doc.tables:
        for row in table.rows:
            row_cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if row_cells:
                parts.append('\t'.join(row_cells))
    if not parts:
        raise ValueError('The DOCX file contains no readable text.')
    return '\n\n'.join(parts)


def _extract_html_from_docx(file_bytes: bytes) -> str:
    """
    Extract article content as HTML from DOCX, PRESERVING:
      - Paragraph structure
      - Heading levels (h1–h6)
      - Hyperlinks with exact URL and anchor text
      - Bold / italic (as <strong> / <em>)
      - Lists (ul/ol)
      - Tables

    This is the source-of-truth content. The AI MUST NOT alter this HTML —
    it is only used for SEO metadata generation and structure analysis.
    """
    try:
        from docx import Document
        from docx.oxml.ns import qn
        from lxml import etree
    except ImportError as exc:
        raise RuntimeError(
            'python-docx and lxml are required. Add them to requirements.txt.'
        ) from exc

    try:
        doc = Document(io.BytesIO(file_bytes))
    except Exception as exc:
        log.error('Failed to open DOCX for HTML extraction: %s', exc)
        raise ValueError(f'Could not open DOCX file: {exc}') from exc

    # Build a relationship map: rId -> target URL
    hyperlink_rels: dict[str, str] = {}
    for rel in doc.part.rels.values():
        if "hyperlink" in rel.reltype.lower():
            target_val = getattr(rel, "target_ref", None) or getattr(rel, "_target", "")
            hyperlink_rels[rel.rId] = target_val

    # Build numbering format lookup from word/numbering.xml so <ol> vs <ul> and nesting work accurately
    _W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    num_to_abstract: dict[str, str] = {}
    abstract_lvl_fmt: dict[tuple[str, int], str] = {}
    num_lvl_override_fmt: dict[tuple[str, int], str] = {}
    try:
        numbering_part = getattr(doc.part, "numbering_part", None)
        numbering_root = getattr(numbering_part, "numbering_definitions", None)
        numbering_el = getattr(numbering_root, "_numbering", None)
        if numbering_el is not None:
            for abs_el in numbering_el.findall(f"{_W_NS}abstractNum"):
                abs_id = abs_el.get(f"{_W_NS}abstractNumId")
                if not abs_id:
                    continue
                for lvl_el in abs_el.findall(f"{_W_NS}lvl"):
                    ilvl_str = lvl_el.get(f"{_W_NS}ilvl") or "0"
                    fmt_el = lvl_el.find(f"{_W_NS}numFmt")
                    if fmt_el is not None and ilvl_str.isdigit():
                        fmt_val = fmt_el.get(f"{_W_NS}val")
                        if fmt_val:
                            abstract_lvl_fmt[(abs_id, int(ilvl_str))] = fmt_val
            for num_el in numbering_el.findall(f"{_W_NS}num"):
                num_id = num_el.get(f"{_W_NS}numId")
                abs_ref = num_el.find(f"{_W_NS}abstractNumId")
                if num_id and abs_ref is not None:
                    abs_val = abs_ref.get(f"{_W_NS}val")
                    if abs_val:
                        num_to_abstract[num_id] = abs_val
                if num_id:
                    for ov_el in num_el.findall(f"{_W_NS}lvlOverride"):
                        ov_ilvl = ov_el.get(f"{_W_NS}ilvl") or "0"
                        lvl_el = ov_el.find(f"{_W_NS}lvl")
                        fmt_el = lvl_el.find(f"{_W_NS}numFmt") if lvl_el is not None else None
                        if fmt_el is not None and ov_ilvl.isdigit():
                            fmt_val = fmt_el.get(f"{_W_NS}val")
                            if fmt_val:
                                num_lvl_override_fmt[(num_id, int(ov_ilvl))] = fmt_val
    except Exception:
        pass

    _ORDERED_NUM_FMTS = frozenset({
        "decimal", "lowerRoman", "upperRoman", "lowerLetter", "upperLetter",
        "ordinal", "cardinalText", "ordinalText", "decimalZero",
    })
    _OUTLINE_CALLOUT_PREFIX = re.compile(
        r"^(?:notes?|tips?|warnings?|caution|disclaimer|source|search\s+intent|"
        r"category|categories|meta\s+description|url\s+slug|slug|author|"
        r"focus\s+keyphrase|keywords?|summary)\s*:",
        re.IGNORECASE,
    )

    def _inspect_list_meta(para) -> Optional[dict]:
        """Return {'tag': 'ul'|'ol', 'level': int, 'num_id': str} if paragraph is a list item."""
        num_pr = None
        p_pr = getattr(para._element, "pPr", None)
        if p_pr is not None:
            num_pr = p_pr.find(f"{_W_NS}numPr")
        style_obj = getattr(para, "style", None)
        if num_pr is None and style_obj is not None:
            st_el = getattr(style_obj, "_element", None)
            st_ppr = st_el.find(f"{_W_NS}pPr") if st_el is not None else None
            if st_ppr is not None:
                num_pr = st_ppr.find(f"{_W_NS}numPr")

        style_name = (style_obj.name or "").lower() if style_obj else ""
        style_id = (getattr(style_obj, "style_id", None) or "").lower() if style_obj else ""
        combined_style = f"{style_name} {style_id}".strip()

        if num_pr is None:
            if "list" in combined_style:
                tag = "ol" if ("number" in combined_style and "bullet" not in combined_style) else "ul"
                return {"tag": tag, "level": 0, "num_id": f"style:{style_id or style_name}"}
            return None

        num_id_el = num_pr.find(f"{_W_NS}numId")
        ilvl_el = num_pr.find(f"{_W_NS}ilvl")
        num_id = num_id_el.get(f"{_W_NS}val") if num_id_el is not None else ""
        if num_id == "0":
            return None
        ilvl_str = ilvl_el.get(f"{_W_NS}val") if ilvl_el is not None else "0"
        ilvl = int(ilvl_str) if ilvl_str and ilvl_str.isdigit() else 0

        fmt = num_lvl_override_fmt.get((num_id, ilvl))
        if not fmt and num_id in num_to_abstract:
            fmt = abstract_lvl_fmt.get((num_to_abstract[num_id], ilvl))

        if fmt:
            list_tag = "ol" if fmt in _ORDERED_NUM_FMTS else "ul"
        elif "number" in combined_style and "bullet" not in combined_style:
            list_tag = "ol"
        else:
            list_tag = "ul"

        return {"tag": list_tag, "level": ilvl, "num_id": num_id or "default"}

    def _detect_heading_level(para, list_meta: Optional[dict]) -> Optional[int]:
        """
        Determine genuine heading level strictly:
        1. Explicit Word Heading 1-6 / Title / Subtitle styles take precedence.
        2. List items (<w:numPr> / List styles) without an explicit Heading style are NEVER headings.
        3. <w:outlineLvl> on Normal/non-heading paragraphs is honored only for concise, emphasized
           heading-like lines (not unbolded body prose, callouts, or sentence-terminated paragraphs).
        """
        style_obj = getattr(para, "style", None)
        style_name = (style_obj.name or "").lower() if style_obj else ""
        style_id = (getattr(style_obj, "style_id", None) or "").lower() if style_obj else ""
        combined = f"{style_name} {style_id}".strip()

        # 1. Explicit Word heading styles first
        if "subtitle" in combined:
            return 2
        if "title" in combined and "list" not in combined:
            return 1
        m_style = re.search(r"\bheading\s*([1-6])\b|\bheading([1-6])\b|\bh([1-6])\b", combined)
        if m_style:
            return int(m_style.group(1) or m_style.group(2) or m_style.group(3))

        # 2. List items without explicit Heading style must always stay list items
        if list_meta is not None or "list" in combined:
            return None

        # 3. Validate <w:outlineLvl> on Normal / non-heading paragraphs
        p_pr = getattr(para._element, "pPr", None)
        if p_pr is None:
            return None
        out_el = p_pr.find(f"{_W_NS}outlineLvl")
        if out_el is None:
            return None
        val_str = out_el.get(f"{_W_NS}val") or out_el.get("val")
        if not (val_str and val_str.isdigit()):
            return None
        val = int(val_str)
        if not (0 <= val <= 5):
            return None

        plain = re.sub(r"\s+", " ", para.text or "").strip()
        if not (2 <= len(plain) <= 140):
            return None
        if _OUTLINE_CALLOUT_PREFIX.match(plain):
            return None
        if plain.endswith((".", ":", "!", ";")):
            return None
        if re.search(r"[.!?]\s+[A-Z]", plain):
            return None

        # Require explicit emphasis (bold across runs or larger heading font size >= 13pt)
        style_bold = bool(getattr(getattr(style_obj, "font", None), "bold", False)) if style_obj else False
        style_size = getattr(getattr(style_obj, "font", None), "size", None) if style_obj else None
        style_pt = style_size.pt if style_size else None

        total_nonws = 0
        bold_nonws = 0
        has_large_font = bool(style_pt and style_pt >= 13.0)
        for rn in para.runs:
            txt_clean = re.sub(r"\s+", "", rn.text or "")
            if not txt_clean:
                continue
            r_pt = rn.font.size.pt if rn.font and rn.font.size else style_pt
            if r_pt and r_pt >= 13.0:
                has_large_font = True
            is_r_bold = rn.bold if rn.bold is not None else style_bold
            total_nonws += len(txt_clean)
            if is_r_bold:
                bold_nonws += len(txt_clean)

        if has_large_font or (total_nonws > 0 and (bold_nonws / total_nonws) >= 0.75):
            return val + 1
        return None

    def _run_html(run) -> str:
        """Convert a single run to HTML, preserving bold/italic."""
        text = run.text
        if not text:
            return ""
        # Escape HTML entities
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        if run.bold:
            text = f"<strong>{text}</strong>"
        if run.italic:
            text = f"<em>{text}</em>"
        return text

    def _para_html(para) -> tuple[str, Optional[dict]]:
        """Convert a paragraph to HTML and list metadata, preserving headings, lists, and hyperlinks."""
        list_meta = _inspect_list_meta(para)
        heading_level = _detect_heading_level(para, list_meta)

        # Flatten structured tags if any (w:sdt, w:ins, w:smartTag)
        def _flatten_children(container):
            items = []
            for ch in container:
                ch_tag = etree.QName(ch.tag).localname if ch.tag else ""
                if ch_tag in ("sdt", "ins", "smartTag"):
                    content_elem = next((sub for sub in ch if etree.QName(sub.tag).localname == "sdtContent"), ch)
                    items.extend(_flatten_children(content_elem))
                else:
                    items.append(ch)
            return items

        children = _flatten_children(para._element)
        inner_parts: list[str] = []
        i = 0

        while i < len(children):
            child = children[i]
            tag = etree.QName(child.tag).localname if child.tag else ""

            if tag == "hyperlink":
                # Extract rId attribute with multiple namespace fallbacks
                r_id = (
                    child.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                    or child.get("r:id")
                    or child.get("id")
                    or next((v for k, v in child.attrib.items() if k.endswith("}id") or k == "id" or k.endswith(":id")), "")
                )
                href = hyperlink_rels.get(r_id, "") if r_id else ""
                if not href:
                    anchor_attr = child.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}anchor") or child.get("w:anchor") or child.get("anchor")
                    if anchor_attr and (anchor_attr.startswith("http://") or anchor_attr.startswith("https://")):
                        href = anchor_attr
                # Collect all run text inside the hyperlink
                link_text = "".join(
                    (run.text or "") for run in child.iter()
                    if etree.QName(run.tag).localname == "t"
                )
                link_text = link_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                if href and link_text:
                    inner_parts.append(f'<a href="{href}">{link_text}</a>')
                elif link_text:
                    inner_parts.append(link_text)
                i += 1
                continue

            elif tag == "fldSimple":
                # Handle simple fields: <w:fldSimple w:instr=" HYPERLINK \"url\" ">
                instr = (
                    child.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instr")
                    or child.get("w:instr")
                    or child.get("instr")
                    or ""
                )
                m_url = re.search(r'HYPERLINK\s+"?([^"\s>]+)"?', instr, re.IGNORECASE)
                fld_href = m_url.group(1).strip() if m_url else ""
                link_text = "".join(
                    (run.text or "") for run in child.iter()
                    if etree.QName(run.tag).localname == "t"
                )
                link_text = link_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                if fld_href and link_text:
                    inner_parts.append(f'<a href="{fld_href}">{link_text}</a>')
                elif link_text:
                    inner_parts.append(link_text)
                i += 1
                continue

            elif tag == "r":
                # Check for complex field begin: <w:fldChar w:fldCharType="begin"/>
                fc_begin = next(
                    (
                        e for e in child
                        if etree.QName(e.tag).localname == "fldChar"
                        and (e.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldCharType") or e.get("w:fldCharType") or e.get("fldCharType")) == "begin"
                    ),
                    None,
                )
                if fc_begin is not None:
                    field_url = ""
                    field_text_parts = []
                    j = i + 1
                    in_separate = False
                    while j < len(children):
                        next_ch = children[j]
                        next_tag = etree.QName(next_ch.tag).localname if next_ch.tag else ""
                        if next_tag == "r":
                            it_elem = next((e for e in next_ch if etree.QName(e.tag).localname == "instrText"), None)
                            if it_elem is not None and it_elem.text:
                                m_hl = re.search(r'HYPERLINK\s+"?([^"\s>]+)"?', it_elem.text, re.IGNORECASE)
                                if m_hl:
                                    field_url = m_hl.group(1).strip()
                            fc_elem = next((e for e in next_ch if etree.QName(e.tag).localname == "fldChar"), None)
                            if fc_elem is not None:
                                fct = fc_elem.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldCharType") or fc_elem.get("w:fldCharType") or fc_elem.get("fldCharType")
                                if fct == "separate":
                                    in_separate = True
                                elif fct == "end":
                                    j += 1
                                    break
                            elif in_separate:
                                t_elem = next((e for e in next_ch if etree.QName(e.tag).localname == "t"), None)
                                if t_elem is not None and t_elem.text:
                                    field_text_parts.append(t_elem.text)
                        j += 1

                    fld_text = "".join(field_text_parts).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    if field_url and fld_text:
                        inner_parts.append(f'<a href="{field_url}">{fld_text}</a>')
                        i = j
                        continue
                    elif fld_text:
                        inner_parts.append(fld_text)
                        i = j
                        continue

                # Check for inline drawings/images
                drawings = child.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}drawing")
                for drawing in drawings:
                    blip = next((e for e in drawing.iter() if e.tag.endswith("}blip")), None)
                    if blip is not None:
                        embed_id = blip.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed")
                        rel = doc.part.rels.get(embed_id) if embed_id else None
                        if rel:
                            img_filename = os.path.basename(str(rel.target_part.partname))
                            doc_pr = next((e for e in drawing.iter() if e.tag.endswith("}docPr")), None)
                            alt_text = doc_pr.get("descr") or doc_pr.get("name") or "" if doc_pr is not None else ""
                            alt_clean = alt_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
                            inner_parts.append(f'<img src="{img_filename}" alt="{alt_clean}" style="max-width: 700px; height: auto;" />')

                # Regular run
                from docx.text.run import Run
                try:
                    run_obj = Run(child, para)
                    inner_parts.append(_run_html(run_obj))
                except Exception:
                    t_elems = child.findall(
                        ".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"
                    )
                    text = "".join((e.text or "") for e in t_elems)
                    if text:
                        inner_parts.append(
                            text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                        )
                i += 1
                continue

            i += 1

        inner = "".join(inner_parts).strip()
        if not inner:
            return "", None

        if heading_level:
            return f"<h{heading_level}>{inner}</h{heading_level}>", None

        if list_meta is not None:
            return f"<li>{inner}</li>", list_meta

        return f"<p>{inner}</p>", None

    # Process all paragraphs, preserving bullet/numbered list grouping, nesting, and order
    html_parts: list[str] = []
    list_stack: list[dict] = []  # each: {"tag": "ul"|"ol", "level": int, "num_id": str, "li_open": bool}

    def _close_one_list() -> None:
        top = list_stack.pop()
        if top["li_open"]:
            html_parts[-1] = f"{html_parts[-1]}</li>"
        html_parts.append(f"</{top['tag']}>")

    def _close_all_lists() -> None:
        while list_stack:
            _close_one_list()

    for para in doc.paragraphs:
        part, list_meta = _para_html(para)
        if not part:
            continue

        if list_meta is not None:
            l_tag = list_meta["tag"]
            l_lvl = list_meta["level"]
            l_num = list_meta["num_id"]

            while list_stack and list_stack[-1]["level"] > l_lvl:
                _close_one_list()

            if list_stack and list_stack[-1]["level"] == l_lvl:
                if list_stack[-1]["tag"] != l_tag or list_stack[-1]["num_id"] != l_num:
                    _close_one_list()

            if not list_stack or list_stack[-1]["level"] < l_lvl:
                html_parts.append(f"<{l_tag}>")
                list_stack.append({"tag": l_tag, "level": l_lvl, "num_id": l_num, "li_open": False})

            # Close previous open <li> at this level (or flush flat items cleanly)
            if list_stack[-1]["li_open"]:
                html_parts[-1] = f"{html_parts[-1]}</li>"
                list_stack[-1]["li_open"] = False

            inner_li = part[4:-5] if part.startswith("<li>") and part.endswith("</li>") else part
            html_parts.append(f"<li>{inner_li}")
            list_stack[-1]["li_open"] = True
        else:
            _close_all_lists()
            html_parts.append(part)

    _close_all_lists()

    # Process tables with hyperlink and formatting preservation
    for table in doc.tables:
        html_parts.append("<table>")
        for row in table.rows:
            html_parts.append("<tr>")
            for cell in row.cells:
                cell_p_parts = []
                for p in cell.paragraphs:
                    p_res, _ = _para_html(p)
                    if p_res:
                        p_inner = re.sub(r"^<p\b[^>]*>(.*?)</p>$", r"\1", p_res.strip(), flags=re.DOTALL | re.IGNORECASE)
                        cell_p_parts.append(p_inner)
                cell_td_content = "<br/>".join(cell_p_parts) if cell_p_parts else cell.text.strip().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                html_parts.append(f"<td>{cell_td_content}</td>")
            html_parts.append("</tr>")
        html_parts.append("</table>")

    result = "\n".join(part for part in html_parts if part)

    # Re-verify all hyperlinks from relationships: if any anchor text exists in extracted HTML without <a>, wrap it
    for r_id, target_url in hyperlink_rels.items():
        if target_url and target_url.startswith(("http://", "https://")) and target_url not in result:
            # Look for paragraphs or elements with this link's anchor
            for p in doc.paragraphs:
                for child in p._element:
                    if etree.QName(child.tag).localname == "hyperlink":
                        child_rid = child.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id") or child.get("r:id") or child.get("id")
                        if child_rid == r_id:
                            anchor_t = "".join((run.text or "") for run in child.iter() if etree.QName(run.tag).localname == "t").strip()
                            if anchor_t and anchor_t in result and target_url not in result:
                                pat = re.compile(rf'(?<!<a[^>]*>)(\b{re.escape(anchor_t)}\b)(?![^<]*</a>)')
                                result, _ = pat.subn(f'<a href="{target_url}">{anchor_t}</a>', result, count=1)

    log.info("DOCX HTML extraction complete: %d characters", len(result))
    return result


def _extract_hyperlinks_from_docx(file_bytes: bytes) -> list[dict]:
    """
    Extract all hyperlinks from a DOCX file.

    Returns a list of dicts: { url, anchor_text }
    These must be preserved exactly in the final WordPress article.
    """
    try:
        from docx import Document
        from lxml import etree
    except ImportError as exc:
        raise RuntimeError('python-docx and lxml are required.') from exc

    try:
        doc = Document(io.BytesIO(file_bytes))
    except Exception as exc:
        raise ValueError(f'Could not open DOCX file: {exc}') from exc

    # Relationship map: rId -> URL
    hyperlink_rels: dict[str, str] = {}
    for rel in doc.part.rels.values():
        if "hyperlink" in rel.reltype.lower():
            target_val = getattr(rel, "target_ref", None) or getattr(rel, "_target", "")
            hyperlink_rels[rel.rId] = target_val

    links: list[dict] = []
    seen_urls: set[str] = set()

    # Collect all paragraphs from both body and tables
    all_paras = list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                all_paras.extend(cell.paragraphs)

    def _flatten_children(container):
        items = []
        for ch in container:
            ch_tag = etree.QName(ch.tag).localname if ch.tag else ""
            if ch_tag in ("sdt", "ins", "smartTag"):
                content_elem = next((sub for sub in ch if etree.QName(sub.tag).localname == "sdtContent"), ch)
                items.extend(_flatten_children(content_elem))
            else:
                items.append(ch)
        return items

    for para in all_paras:
        children = _flatten_children(para._element)
        i = 0
        while i < len(children):
            child = children[i]
            tag = etree.QName(child.tag).localname if child.tag else ""
            if tag == "hyperlink":
                r_id = (
                    child.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                    or child.get("r:id")
                    or child.get("id")
                    or next((v for k, v in child.attrib.items() if k.endswith("}id") or k == "id" or k.endswith(":id")), "")
                )
                href = hyperlink_rels.get(r_id, "") if r_id else ""
                if not href:
                    anchor_attr = child.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}anchor") or child.get("w:anchor") or child.get("anchor")
                    if anchor_attr and (anchor_attr.startswith("http://") or anchor_attr.startswith("https://")):
                        href = anchor_attr
                anchor = "".join(
                    (run.text or "") for run in child.iter()
                    if etree.QName(run.tag).localname == "t"
                )
                if href and href not in seen_urls:
                    seen_urls.add(href)
                    links.append({"url": href, "anchor_text": anchor.strip()})
                i += 1
                continue

            elif tag == "fldSimple":
                instr = (
                    child.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instr")
                    or child.get("w:instr")
                    or child.get("instr")
                    or ""
                )
                m_url = re.search(r'HYPERLINK\s+"?([^"\s>]+)"?', instr, re.IGNORECASE)
                fld_href = m_url.group(1).strip() if m_url else ""
                anchor = "".join(
                    (run.text or "") for run in child.iter()
                    if etree.QName(run.tag).localname == "t"
                )
                if fld_href and fld_href not in seen_urls:
                    seen_urls.add(fld_href)
                    links.append({"url": fld_href, "anchor_text": anchor.strip()})
                i += 1
                continue

            elif tag == "r":
                fc_begin = next(
                    (
                        e for e in child
                        if etree.QName(e.tag).localname == "fldChar"
                        and (e.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldCharType") or e.get("w:fldCharType") or e.get("fldCharType")) == "begin"
                    ),
                    None,
                )
                if fc_begin is not None:
                    field_url = ""
                    field_text_parts = []
                    j = i + 1
                    in_separate = False
                    while j < len(children):
                        next_ch = children[j]
                        next_tag = etree.QName(next_ch.tag).localname if next_ch.tag else ""
                        if next_tag == "r":
                            it_elem = next((e for e in next_ch if etree.QName(e.tag).localname == "instrText"), None)
                            if it_elem is not None and it_elem.text:
                                m_hl = re.search(r'HYPERLINK\s+"?([^"\s>]+)"?', it_elem.text, re.IGNORECASE)
                                if m_hl:
                                    field_url = m_hl.group(1).strip()
                            fc_elem = next((e for e in next_ch if etree.QName(e.tag).localname == "fldChar"), None)
                            if fc_elem is not None:
                                fct = fc_elem.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}fldCharType") or fc_elem.get("w:fldCharType") or fc_elem.get("fldCharType")
                                if fct == "separate":
                                    in_separate = True
                                elif fct == "end":
                                    j += 1
                                    break
                            elif in_separate:
                                t_elem = next((e for e in next_ch if etree.QName(e.tag).localname == "t"), None)
                                if t_elem is not None and t_elem.text:
                                    field_text_parts.append(t_elem.text)
                        j += 1
                    fld_text = "".join(field_text_parts).strip()
                    if field_url and field_url not in seen_urls:
                        seen_urls.add(field_url)
                        links.append({"url": field_url, "anchor_text": fld_text})
                    i = j
                    continue
            i += 1

    log.info("DOCX hyperlink extraction: %d links found", len(links))
    return links


def _extract_embedded_images(file_bytes: bytes) -> list[dict]:
    """Extract image parts embedded in a DOCX, preserving their source names."""
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError('python-docx is not installed. Add it to requirements.txt.') from exc

    doc = Document(io.BytesIO(file_bytes))
    images: list[dict] = []
    seen_parts: set[str] = set()
    for shape in doc.inline_shapes:
        embed_id = next(
            (
                element.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed')
                for element in shape._inline.iter()
                if element.tag.endswith('}blip')
            ),
            None,
        )
        if not embed_id:
            continue
        relationship = doc.part.rels.get(embed_id)
        if relationship is None or relationship.target_ref in seen_parts:
            continue
        target_part = relationship.target_part
        part_name = str(target_part.partname)
        seen_parts.add(part_name)
        filename = os.path.basename(part_name)
        description = getattr(shape._inline.docPr, 'descr', '') or ''
        # Check for image hyperlink (<a:hlinkClick> inside pic:nvPicPr / docPr)
        image_link_url = ""
        for elem in shape._inline.iter():
            local = elem.tag.rsplit('}', 1)[-1] if elem.tag else ''
            if local == 'hlinkClick':
                hr_id = elem.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id') or ''
                rel_obj = doc.part.rels.get(hr_id) if hr_id else None
                if rel_obj is not None:
                    image_link_url = str(getattr(rel_obj, 'target_ref', '') or '')
                break
        images.append({
            'filename': filename,
            'content': target_part.blob,
            'content_type': target_part.content_type,
            'alt_text': description,
            'link_url': image_link_url,
        })
    return images


def capitalize_image_link_text(html_content: str) -> str:
    """
    Capitalize the first letter of linked text associated with an image
    (e.g. <a href="...">photo credit</a> immediately after/containing an <img>).
    Preserves URLs, tags, and all other article content untouched.
    """
    if not html_content or "<img" not in html_content.lower():
        return html_content

    def _cap_first_letter(text: str) -> str:
        for idx, ch in enumerate(text):
            if ch.isalpha():
                return text[:idx] + ch.upper() + text[idx + 1:]
        return text

    # Case 1: <a ...><img ...>some text</a> or <a ...>some text<img ...></a>
    def _fix_anchor_with_img(m: re.Match) -> str:
        open_tag, inner, close_tag = m.group(1), m.group(2), m.group(3)
        if "<img" not in inner.lower():
            return m.group(0)
        parts = re.split(r'(<[^>]+>)', inner)
        for i, p in enumerate(parts):
            if not p.startswith("<") and any(c.isalpha() for c in p):
                parts[i] = _cap_first_letter(p)
                break
        return f"{open_tag}{''.join(parts)}{close_tag}"

    return re.sub(
        r'(<a\b[^>]*>)(.*?)(</a>)',
        _fix_anchor_with_img,
        html_content,
        flags=re.IGNORECASE | re.DOTALL,
    )


def detect_bold_fake_headings(html_content: str) -> list[str]:
    """
    Detect standalone short paragraphs wrapped entirely in <strong>/<b> that
    look like fake headings instead of semantic <h2>/<h3>/<h4> tags.
    Read-only: never converts normal paragraphs into bold or alters meaning.
    """
    if not html_content:
        return []
    suspects: list[str] = []
    for m in re.finditer(
        r'<p\b[^>]*>\s*<(?:strong|b)\b[^>]*>([^<]{4,90})</(?:strong|b)>\s*</p>',
        html_content,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        text = re.sub(r'\s+', ' ', m.group(1)).strip()
        if text and not text.endswith(('.', '!', '?')) and len(text.split()) <= 12:
            suspects.append(text)
    return suspects


def _extract_article_title_from_html(html_content: str) -> str:
    """Extract the H1 title from the HTML content for duplicate check purposes."""
    import re
    h1_match = re.search(r'<h1[^>]*>(.*?)</h1>', html_content, re.IGNORECASE | re.DOTALL)
    if h1_match:
        # Strip tags inside the h1
        title = re.sub(r'<[^>]+>', '', h1_match.group(1)).strip()
        return title
    # Fall back to first <p> text
    p_match = re.search(r'<p[^>]*>(.*?)</p>', html_content, re.IGNORECASE | re.DOTALL)
    if p_match:
        return re.sub(r'<[^>]+>', '', p_match.group(1)).strip()[:120]
    return ""


async def download_and_extract(
    attachment_url: str,
    filename: str,
    content_type: str,
    byte_size: Optional[int],
    access_token: str,
) -> dict:
    lower_name = (filename or '').lower()
    lower_ct = (content_type or '').lower()
    is_docx = (
        lower_name.endswith('.docx')
        or 'application/vnd.openxmlformats' in lower_ct
        or 'officedocument.wordprocessingml' in lower_ct
    )
    if not is_docx:
        raise ValueError(
            f'Unsupported file type: {repr(filename)}. Only .docx files are supported.'
        )
    log.info('Downloading attachment: %s (%s bytes)', filename, byte_size)
    file_bytes = await _download_basecamp_file(attachment_url, access_token)
    if not file_bytes:
        raise ValueError('Downloaded file is empty.')

    log.info('Extracting text from DOCX: %s', filename)
    extracted_text = _extract_text_from_docx(file_bytes)

    log.info('Extracting HTML with hyperlinks from DOCX: %s', filename)
    try:
        extracted_html = _extract_html_from_docx(file_bytes)
    except Exception as exc:
        log.warning('HTML extraction failed, falling back to plain text: %s', exc)
        extracted_html = ""

    log.info('Extracting hyperlinks from DOCX: %s', filename)
    try:
        docx_hyperlinks = _extract_hyperlinks_from_docx(file_bytes)
    except Exception as exc:
        log.warning('Hyperlink extraction failed: %s', exc)
        docx_hyperlinks = []

    embedded_images = _extract_embedded_images(file_bytes)
    char_count = len(extracted_text)
    log.info(
        'Extracted %d characters, %d hyperlinks, and %d embedded images from %s',
        char_count,
        len(docx_hyperlinks),
        len(embedded_images),
        filename,
    )

    # Extract article title from HTML for duplicate checking
    article_title_from_h1 = _extract_article_title_from_html(extracted_html) if extracted_html else ""

    return {
        'filename': filename,
        'content_type': content_type,
        'byte_size': byte_size or len(file_bytes),
        'character_count': char_count,
        'extracted_text': extracted_text,
        'extracted_html': extracted_html,
        'docx_hyperlinks': docx_hyperlinks,
        'embedded_images': embedded_images,
        'article_title_from_h1': article_title_from_h1,
    }