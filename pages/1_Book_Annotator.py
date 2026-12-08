import fitz
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from utils.annotator import (
    _normalize_key,
    annotate_html,
    build_styled_document,
    extract_pdf_to_html,
    render_pdf_bytes,
)
from utils.db import (
    fetch_all_vocab,
    get_backend_label,
    init_db,
    parse_uploaded_csv,
    upsert_vocab_df,
)

st.set_page_config(page_title="Book Annotator", page_icon="📄", layout="wide")
init_db()

st.sidebar.caption(f"Storage: **{get_backend_label()}**")
st.title("📄 Annotated Book Generator (PDF + CSV)")
st.caption("Upload an English book PDF and vocabulary CSV to merge inline Bangla meanings and export a print-ready PDF.")

# --- Source Inputs ---
col1, col2 = st.columns(2)

with col1:
    pdf_file = st.file_uploader("1. Upload Book PDF", type=["pdf"])

with col2:
    vocab_source = st.radio(
        "2. Vocabulary Source",
        ["Upload CSV File", "Use Saved Library Book"],
        horizontal=True,
    )
    csv_file = None
    selected_library_book = None
    save_to_library = True

    if vocab_source == "Upload CSV File":
        csv_file = st.file_uploader("Upload Vocabulary CSV", type=["csv"])
        save_to_library = st.checkbox(
            "Also save uploaded CSV to Flashcard & Exam Library",
            value=True,
        )
    else:
        lib_df = fetch_all_vocab()
        books = sorted(lib_df["book"].dropna().unique().tolist()) if not lib_df.empty else []
        if books:
            selected_library_book = st.selectbox("Select Book from Library", ["All Books"] + books)
        else:
            st.warning("No books saved in the library yet. Switch to 'Upload CSV File'.")

# --- PDF & Formatting Settings ---
total_pdf_pages = 1
pdf_bytes = None
if pdf_file is not None:
    pdf_bytes = pdf_file.getvalue()
    with fitz.open(stream=pdf_bytes, filetype="pdf") as tmp_doc:
        total_pdf_pages = len(tmp_doc)
    st.info(f"Loaded **{pdf_file.name}** — {total_pdf_pages} PDF page(s) detected.")

with st.expander("Formatting & Matching Settings", expanded=True):
    s1, s2, s3, s4 = st.columns(4)
    start_page = s1.number_input("Start PDF Page", min_value=1, max_value=total_pdf_pages, value=1)
    end_page = s2.number_input(
        "End PDF Page",
        min_value=int(start_page),
        max_value=total_pdf_pages,
        value=min(total_pdf_pages, int(start_page) + 29),
    )
    first_printed_page = s3.number_input(
        "First Printed Page # (for [p. X])",
        min_value=1,
        value=int(start_page),
        help="If PDF page 1 is actually page 133 of the book, enter 133.",
    )
    occurrence_label = s4.selectbox(
        "Annotation Frequency",
        [
            "First occurrence per book (Recommended)",
            "First occurrence per page",
            "Every occurrence",
        ],
    )

    f1, f2, f3, f4 = st.columns(4)
    show_page_tags = f1.checkbox("Show [p. X] page tags", value=True)
    font_size_pt = f2.slider("English Font Size (pt)", 12.0, 20.0, 16.0, 0.5)
    bn_font_size_pt = f3.slider("Bangla Font Size (pt)", 10.0, 17.0, 13.0, 0.5)
    accent_color = f4.color_picker("Highlight Color", "#B22222")

    m1, m2 = st.columns(2)
    trim_header_pct = m1.slider("Ignore Top Margin Header (%)", 0.0, 15.0, 4.0, 1.0) / 100.0
    trim_footer_pct = m2.slider("Ignore Bottom Margin Footer (%)", 0.0, 15.0, 4.0, 1.0) / 100.0

occurrence_map = {
    "First occurrence per book (Recommended)": "first_per_book",
    "First occurrence per page": "first_per_page",
    "Every occurrence": "all",
}

generate_clicked = st.button("Generate Annotated Book", type="primary", use_container_width=True)

if generate_clicked:
    if pdf_bytes is None:
        st.error("Please upload a PDF file first.")
        st.stop()

    vocab_df = pd.DataFrame()
    if vocab_source == "Upload CSV File":
        if csv_file is None:
            st.error("Please upload a vocabulary CSV file.")
            st.stop()
        try:
            default_book = pdf_file.name.rsplit(".", 1)[0]
            vocab_df, warnings = parse_uploaded_csv(csv_file, default_book=default_book)
            for w in warnings:
                st.warning(w)
            if save_to_library and not vocab_df.empty:
                res = upsert_vocab_df(vocab_df)
                st.success(
                    f"Synced to Library: **{res['inserted']}** new terms added, **{res['updated']}** updated."
                )
        except Exception as e:
            st.error(f"CSV error: {e}")
            st.stop()
    else:
        lib_df = fetch_all_vocab()
        if lib_df.empty:
            st.error("Vocabulary library is empty.")
            st.stop()
        vocab_df = lib_df if selected_library_book == "All Books" else lib_df[lib_df["book"] == selected_library_book]

    if vocab_df.empty:
        st.error("No valid vocabulary rows found to annotate.")
        st.stop()

    # Collect all normalized terms & aliases so hyphenation fixer preserves compound vocab words
    vocab_keys = set()
    for _, row in vocab_df.iterrows():
        vocab_keys.add(_normalize_key(str(row["term"])))
        for al in str(row.get("aliases") or "").split("|"):
            if al.strip():
                vocab_keys.add(_normalize_key(al))

    with st.spinner("Extracting PDF text & tables and merging Bangla annotations..."):
        raw_body_html, pages_processed = extract_pdf_to_html(
            pdf_bytes=pdf_bytes,
            start_page=int(start_page),
            end_page=int(end_page),
            first_printed_page=int(first_printed_page),
            show_page_tags=show_page_tags,
            trim_header_pct=trim_header_pct,
            trim_footer_pct=trim_footer_pct,
            vocab_keys=vocab_keys,
        )

        annotated_body, stats = annotate_html(
            body_html=raw_body_html,
            vocab_df=vocab_df,
            occurrence_mode=occurrence_map[occurrence_label],
        )

        book_title = pdf_file.name.rsplit(".", 1)[0]
        preview_html = build_styled_document(
            annotated_body,
            title=book_title,
            font_size_pt=font_size_pt,
            bn_font_size_pt=bn_font_size_pt,
            accent_color=accent_color,
            for_browser_preview=True,
        )
        pdf_html = build_styled_document(
            annotated_body,
            title=book_title,
            font_size_pt=font_size_pt,
            bn_font_size_pt=bn_font_size_pt,
            accent_color=accent_color,
            for_browser_preview=False,
        )

        pdf_output = None
        pdf_error = None
        try:
            pdf_output = render_pdf_bytes(pdf_html)
        except Exception as e:
            pdf_error = str(e)

    st.session_state["annotator_result"] = {
        "book_title": book_title,
        "pages_processed": pages_processed,
        "stats": stats,
        "preview_html": preview_html,
        "pdf_html": pdf_html,
        "pdf_output": pdf_output,
        "pdf_error": pdf_error,
    }

# --- Display Generated Output ---
if "annotator_result" in st.session_state:
    res = st.session_state["annotator_result"]
    stats = res["stats"]

    st.divider()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Pages Processed", res["pages_processed"])
    m2.metric("Annotations Inserted", stats["total_annotations"])
    m3.metric("Unique Terms Matched", f"{stats['unique_matched']} / {stats['total_vocab_provided']}")
    m4.metric("Unmatched CSV Terms", len(stats["unmatched_terms"]))

    dl1, dl2 = st.columns(2)
    with dl1:
        if res["pdf_output"]:
            st.download_button(
                label="⬇️ Download Annotated PDF",
                data=res["pdf_output"],
                file_name=f"{res['book_title']}_annotated.pdf",
                mime="application/pdf",
                type="primary",
                use_container_width=True,
            )
        else:
            st.warning(f"PDF export unavailable: {res['pdf_error']}")

    with dl2:
        st.download_button(
            label="⬇️ Download Annotated HTML",
            data=res["preview_html"].encode("utf-8"),
            file_name=f"{res['book_title']}_annotated.html",
            mime="text/html",
            use_container_width=True,
        )

    if stats["unmatched_terms"]:
        with st.expander(f"View {len(stats['unmatched_terms'])} unmatched terms (not found in selected page range)"):
            st.write(", ".join(stats["unmatched_terms"][:200]))

    st.subheader("Live Preview")
    components.html(res["preview_html"], height=750, scrolling=True)
