from __future__ import annotations

import html
import re
import statistics
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import pandas as pd
from bs4 import BeautifulSoup, NavigableString

try:
    import weasyprint
except Exception:
    weasyprint = None


def _normalize_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


def build_vocab_lookup(vocab_df: pd.DataFrame) -> tuple[dict[str, tuple[str, str]], re.Pattern | None]:
    """
    Build a case-insensitive lookup mapping every term & alias to (canonical_term_lower, meaning_bn),
    plus a longest-match-first compiled regex pattern.
    """
    lookup: dict[str, tuple[str, str]] = {}

    for _, row in vocab_df.iterrows():
        term = str(row.get("term") or "").strip()
        meaning = str(row.get("meaning_bn") or "").strip()
        if not term or not meaning:
            continue

        canonical = _normalize_key(term)
        if canonical not in lookup:
            lookup[canonical] = (canonical, meaning)

        aliases_raw = str(row.get("aliases") or "").strip()
        if aliases_raw:
            for alias in aliases_raw.split("|"):
                a_clean = _normalize_key(alias)
                if a_clean and a_clean not in lookup:
                    lookup[a_clean] = (canonical, meaning)

    if not lookup:
        return {}, None

    # Longest match first so multi-word idioms/collocations match before single words
    sorted_keys = sorted(lookup.keys(), key=len, reverse=True)
    branches = []
    for k in sorted_keys:
        parts = k.split(" ")
        branches.append(r"\s+".join(re.escape(p) for p in parts))

    pattern = re.compile(r"(?<!\w)(?:" + "|".join(branches) + r")(?!\w)", flags=re.IGNORECASE)
    return lookup, pattern


def _rect_center_inside(inner: fitz.Rect, outer: fitz.Rect) -> bool:
    cx = (inner.x0 + inner.x1) / 2.0
    cy = (inner.y0 + inner.y1) / 2.0
    return outer.x0 <= cx <= outer.x1 and outer.y0 <= cy <= outer.y1


def _table_to_html(rows: list[list[Any]]) -> str:
    cleaned_rows = [r for r in rows if any(cell and str(cell).strip() for cell in r)]
    if not cleaned_rows:
        return ""

    parts = ['<table class="book-table">']
    for r_idx, row in enumerate(cleaned_rows):
        tag = "th" if r_idx == 0 else "td"
        section_open = "<thead>" if r_idx == 0 else ("<tbody>" if r_idx == 1 else "")
        section_close = "</thead>" if r_idx == 0 else ""
        if section_open:
            parts.append(section_open)
        cells = []
        for cell in row:
            text = html.escape(str(cell or "").strip()).replace("\n", "<br/>")
            cells.append(f"<{tag}>{text}</{tag}>")
        parts.append("<tr>" + "".join(cells) + "</tr>")
        if section_close:
            parts.append(section_close)
    if len(cleaned_rows) > 1:
        parts.append("</tbody>")
    parts.append("</table>")
    return "\n".join(parts)


def _render_block_html(
    block: dict,
    body_font_size: float,
    vocab_keys: set[str],
) -> tuple[str, bool]:
    """
    Convert a PyMuPDF text block dict into clean HTML (<p> or <h3>),
    preserving inline italics/bold and fixing line-wrap hyphens.
    """
    lines = block.get("lines", [])
    if not lines:
        return "", False

    span_sizes: list[float] = []
    all_bold = True
    plain_tokens: list[str] = []
    line_htmls: list[tuple[str, str]] = []  # (rendered_html, plain_text)

    for line in lines:
        seg_html = []
        seg_plain = []
        for span in line.get("spans", []):
            txt = span.get("text", "")
            if not txt:
                continue
            flags = int(span.get("flags", 0))
            font_name = str(span.get("font", "")).lower()
            size = float(span.get("size", body_font_size))

            is_italic = bool(flags & 2) or ("italic" in font_name) or ("oblique" in font_name)
            is_bold = bool(flags & 16) or ("bold" in font_name) or ("black" in font_name)

            if txt.strip():
                span_sizes.append(size)
                if not is_bold:
                    all_bold = False

            escaped = html.escape(txt)
            if is_italic and is_bold:
                seg_html.append(f"<strong><em>{escaped}</em></strong>")
            elif is_italic:
                seg_html.append(f"<em>{escaped}</em>")
            else:
                seg_html.append(escaped)
            seg_plain.append(txt)

        joined_plain = "".join(seg_plain).strip()
        if joined_plain:
            line_htmls.append(("".join(seg_html).strip(), joined_plain))
            plain_tokens.append(joined_plain)

    if not line_htmls:
        return "", False

    # Join lines cleanly, stitching soft line-break hyphens
    merged_html = line_htmls[0][0]
    for idx in range(1, len(line_htmls)):
        prev_plain = line_htmls[idx - 1][1]
        curr_html, curr_plain = line_htmls[idx]

        if prev_plain.endswith("-") and curr_plain and curr_plain[0].islower():
            # Check if hyphenated compound word exists in vocab (e.g., counter-threats)
            prev_last = prev_plain.split()[-1] if prev_plain.split() else ""
            curr_first = curr_plain.split()[0] if curr_plain.split() else ""
            candidate_hyphen = re.sub(r"[^\w-]", "", (prev_last + curr_first)).lower()
            if candidate_hyphen in vocab_keys:
                merged_html = merged_html + curr_html
            else:
                # Strip soft wrap hyphen
                merged_html = re.sub(r"-(</(?:em|strong)>)*$", r"\1", merged_html) + curr_html
        else:
            merged_html = merged_html + " " + curr_html

    full_plain = " ".join(plain_tokens)
    avg_size = statistics.mean(span_sizes) if span_sizes else body_font_size

    is_heading = (
        len(full_plain) <= 140
        and (
            avg_size >= body_font_size * 1.14
            or (all_bold and len(full_plain) <= 100 and not full_plain.endswith("."))
        )
    )

    if is_heading:
        return f'<h3 class="book-heading">{merged_html}</h3>', True
    return f'<p class="book-para">{merged_html}</p>', False


def extract_pdf_to_html(
    pdf_bytes: bytes,
    start_page: int = 1,
    end_page: int | None = None,
    first_printed_page: int = 1,
    show_page_tags: bool = True,
    trim_header_pct: float = 0.05,
    trim_footer_pct: float = 0.05,
    vocab_keys: set[str] | None = None,
) -> tuple[str, int]:
    """Extract PDF text blocks and tables into semantic HTML preserving reading order."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    total_pages = len(doc)
    start_idx = max(0, start_page - 1)
    end_idx = min(total_pages, end_page if end_page else total_pages)
    vocab_keys = vocab_keys or set()

    # Estimate document median body font size
    sample_sizes: list[float] = []
    for p_idx in range(start_idx, min(end_idx, start_idx + 10)):
        page_dict = doc[p_idx].get_text("dict")
        for blk in page_dict.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                for sp in ln.get("spans", []):
                    if sp.get("text", "").strip():
                        sample_sizes.append(round(float(sp.get("size", 11.0)), 1))
    body_size = statistics.median(sample_sizes) if sample_sizes else 11.0

    page_sections: list[str] = []

    for offset, p_idx in enumerate(range(start_idx, end_idx)):
        page = doc[p_idx]
        printed_num = first_printed_page + offset
        page_h = page.rect.height
        min_y = page_h * trim_header_pct
        max_y = page_h * (1.0 - trim_footer_pct)

        elements: list[tuple[float, str, bool]] = []  # (y0, html_str, is_paragraph)
        table_rects: list[fitz.Rect] = []

        # 1. Extract tables first so body extractor skips their regions
        try:
            found_tables = page.find_tables()
            for tab in found_tables.tables:
                rect = fitz.Rect(tab.bbox)
                tbl_html = _table_to_html(tab.extract())
                if tbl_html:
                    table_rects.append(rect)
                    elements.append((rect.y0, tbl_html, False))
        except Exception:
            pass

        # 2. Extract text blocks outside tables and header/footer margins
        page_dict = page.get_text("dict")
        for blk in page_dict.get("blocks", []):
            if blk.get("type") != 0:
                continue
            b_rect = fitz.Rect(blk["bbox"])
            cy = (b_rect.y0 + b_rect.y1) / 2.0
            if cy < min_y or cy > max_y:
                continue
            if any(_rect_center_inside(b_rect, t_rect) for t_rect in table_rects):
                continue

            blk_html, is_heading = _render_block_html(blk, body_size, vocab_keys)
            if blk_html:
                elements.append((b_rect.y0, blk_html, not is_heading))

        elements.sort(key=lambda item: item[0])

        # Inject inline [p. X] tag into the first paragraph of the page
        page_tag_inserted = False
        rendered_elements: list[str] = []
        for _, el_html, is_para in elements:
            if show_page_tags and not page_tag_inserted and is_para:
                el_html = el_html.replace(
                    '<p class="book-para">',
                    f'<p class="book-para"><span class="page-tag">[p. {printed_num}]</span> ',
                    1,
                )
                page_tag_inserted = True
            rendered_elements.append(el_html)

        if show_page_tags and not page_tag_inserted and rendered_elements:
            rendered_elements.insert(0, f'<p class="book-para"><span class="page-tag">[p. {printed_num}]</span></p>')

        page_sections.append(
            f'<section class="book-page" data-page="{printed_num}">\n'
            + "\n".join(rendered_elements)
            + "\n</section>"
        )

    doc.close()
    return "\n".join(page_sections), (end_idx - start_idx)


def annotate_html(
    body_html: str,
    vocab_df: pd.DataFrame,
    occurrence_mode: str = "first_per_book",
) -> tuple[str, dict[str, Any]]:
    """
    Inject dark-red underlined English terms + non-underlined Bangla meanings inside HTML text nodes.
    occurrence_mode: 'first_per_book' | 'first_per_page' | 'all'
    """
    lookup, pattern = build_vocab_lookup(vocab_df)
    if not pattern or not lookup:
        return body_html, {"total_annotations": 0, "unique_matched": 0, "unmatched_terms": []}

    soup = BeautifulSoup(body_html, "html.parser")
    seen_global: set[str] = set()
    matched_canonicals: set[str] = set()
    total_annotations = 0

    sections = soup.find_all("section", class_="book-page")
    containers = sections if sections else [soup]

    for container in containers:
        seen_local: set[str] = set()
        text_nodes = list(container.find_all(string=True))

        for node in text_nodes:
            if not isinstance(node, NavigableString) or not str(node).strip():
                continue
            parent = node.parent
            if parent is None:
                continue

            # Never re-annotate inside tags we created or non-text elements
            skip = False
            for anc in [parent] + list(parent.parents):
                if getattr(anc, "name", None) in {"script", "style"}:
                    skip = True
                    break
                classes = set(anc.get("class") or []) if hasattr(anc, "get") else set()
                if classes & {"vocab-term", "vocab-bn", "page-tag"}:
                    skip = True
                    break
            if skip:
                continue

            raw_text = str(node)
            matches = list(pattern.finditer(raw_text))
            if not matches:
                continue

            out_parts: list[str] = []
            last_pos = 0
            changed = False

            for m in matches:
                out_parts.append(html.escape(raw_text[last_pos : m.start()]))
                matched_str = m.group(0)
                norm_key = _normalize_key(matched_str)
                entry = lookup.get(norm_key)

                if not entry:
                    out_parts.append(html.escape(matched_str))
                    last_pos = m.end()
                    continue

                canonical, meaning_bn = entry
                already_seen = (
                    (occurrence_mode == "first_per_book" and canonical in seen_global)
                    or (occurrence_mode == "first_per_page" and canonical in seen_local)
                )

                if already_seen:
                    out_parts.append(html.escape(matched_str))
                else:
                    seen_global.add(canonical)
                    seen_local.add(canonical)
                    matched_canonicals.add(canonical)
                    total_annotations += 1
                    changed = True
                    out_parts.append(
                        f'<span class="vocab-term">{html.escape(matched_str)}</span> '
                        f'<span class="vocab-bn">({html.escape(meaning_bn)})</span>'
                    )
                last_pos = m.end()

            if changed:
                out_parts.append(html.escape(raw_text[last_pos:]))
                fragment = BeautifulSoup("".join(out_parts), "html.parser")
                node.replace_with(fragment)

    all_canonicals = {
        _normalize_key(str(t)) for t in vocab_df["term"].dropna().tolist() if str(t).strip()
    }
    unmatched = sorted(all_canonicals - matched_canonicals)

    stats = {
        "total_annotations": total_annotations,
        "unique_matched": len(matched_canonicals),
        "total_vocab_provided": len(all_canonicals),
        "unmatched_terms": unmatched,
    }
    return str(soup), stats


def build_styled_document(
    annotated_body_html: str,
    title: str = "Annotated Book",
    font_size_pt: float = 16.0,
    bn_font_size_pt: float = 13.0,
    accent_color: str = "#B22222",
    for_browser_preview: bool = False,
) -> str:
    """Wrap annotated HTML in publication-grade serif + Bangla CSS."""
    local_bn_font = Path("fonts/NotoSerifBengali-Regular.ttf")
    local_font_css = ""
    if local_bn_font.exists():
        font_uri = local_bn_font.resolve().as_uri()
        local_font_css = f"""
        @font-face {{
            font-family: "Noto Serif Bengali Local";
            src: url("{font_uri}") format("truetype");
            font-weight: 400;
            font-style: normal;
        }}
        """

    google_font_link = (
        '<link href="https://fonts.googleapis.com/css2?family=Noto+Serif+Bengali:wght@400;500&display=swap" rel="stylesheet">'
        if for_browser_preview
        else ""
    )

    body_padding = "padding: 28px 34px; max-width: 820px; margin: 0 auto; background: #ffffff;" if for_browser_preview else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>{html.escape(title)}</title>
{google_font_link}
<style>
{local_font_css}
@page {{
    size: A4;
    margin: 18mm 18mm 18mm 18mm;
}}
body {{
    font-family: "Times New Roman", "Liberation Serif", Georgia, serif;
    font-size: {font_size_pt}pt;
    font-weight: 600;
    line-height: 1.55;
    color: #000000;
    text-align: left;
    {body_padding}
}}
.book-page {{
    margin-bottom: 10px;
}}
.book-para {{
    margin: 0 0 13pt 0;
    orphans: 3;
    widows: 3;
}}
.book-heading {{
    font-size: {font_size_pt + 1.5}pt;
    font-weight: 700;
    margin: 18pt 0 9pt 0;
    color: #000000;
    page-break-after: avoid;
}}
.page-tag {{
    font-family: "Times New Roman", "Liberation Serif", serif;
    font-size: 9.5pt;
    font-weight: 400;
    color: #555555;
    margin-right: 4px;
}}
.vocab-term {{
    color: {accent_color};
    text-decoration: underline;
    text-underline-offset: 3px;
    text-decoration-thickness: 1.4px;
}}
.vocab-bn {{
    font-family: "Noto Serif Bengali Local", "Noto Serif Bengali", "Noto Sans Bengali", "Lohit Bengali", serif;
    font-size: {bn_font_size_pt}pt;
    font-weight: 400;
    color: {accent_color};
    text-decoration: none;
}}
.book-table {{
    width: 100%;
    border-collapse: collapse;
    margin: 14pt 0;
    font-size: {max(font_size_pt - 3.5, 10.5)}pt;
    font-weight: 500;
    line-height: 1.4;
}}
.book-table th, .book-table td {{
    border: 1px solid #333333;
    padding: 6px 8px;
    vertical-align: top;
    text-align: left;
}}
.book-table th {{
    background-color: #f3f3f3;
    font-weight: 700;
}}
</style>
</head>
<body>
{annotated_body_html}
</body>
</html>
"""


def render_pdf_bytes(full_html: str) -> bytes:
    if weasyprint is None:
        raise RuntimeError(
            "WeasyPrint system libraries are unavailable in this environment. "
            "Deploy on Streamlit Cloud with packages.txt or download the HTML file and Print → Save as PDF."
        )
    return weasyprint.HTML(string=full_html).write_pdf()
