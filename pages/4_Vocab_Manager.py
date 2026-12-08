import streamlit as st

from utils.db import (
    bulk_update_items,
    delete_book,
    delete_items,
    export_vocab_csv,
    fetch_all_vocab,
    get_backend_label,
    get_sample_csv_bytes,
    init_db,
    parse_uploaded_csv,
    upsert_vocab_df,
)

st.set_page_config(page_title="Vocab Manager", page_icon="🗂️", layout="wide")
init_db()

st.sidebar.caption(f"Storage: **{get_backend_label()}**")
st.title("🗂️ Vocabulary Manager & CSV Sync")

# --- Section 1: Bulk Upload ---
st.subheader("1. Upload Vocabulary CSV(s)")
u1, u2 = st.columns([3, 1])

with u1:
    uploaded_files = st.file_uploader(
        "Upload one or multiple CSV files (e.g., Parts 1–5 of a book)",
        type=["csv"],
        accept_multiple_files=True,
    )
    overwrite_progress = st.checkbox(
        "Restore status/progress columns if present in CSV (use for restoring backups)",
        value=False,
    )

with u2:
    st.write("")
    st.write("")
    st.download_button(
        label="⬇️ Download Sample CSV",
        data=get_sample_csv_bytes(),
        file_name="sample_vocab_template.csv",
        mime="text/csv",
        use_container_width=True,
    )

if uploaded_files and st.button("Import & Merge CSV(s) into Library", type="primary"):
    total_ins = 0
    total_upd = 0
    for f in uploaded_files:
        try:
            default_book = f.name.rsplit(".", 1)[0]
            parsed_df, warnings = parse_uploaded_csv(f, default_book=default_book)
            for w in warnings:
                st.warning(f"{f.name}: {w}")
            res = upsert_vocab_df(parsed_df, overwrite_progress=overwrite_progress)
            total_ins += res["inserted"]
            total_upd += res["updated"]
        except Exception as e:
            st.error(f"Failed on {f.name}: {e}")
    st.success(f"Import complete: **{total_ins}** inserted, **{total_upd}** updated.")
    st.rerun()

st.divider()

# --- Section 2: Browse, Edit & Export ---
df = fetch_all_vocab()
st.subheader(f"2. Library Explorer ({len(df)} terms)")

if df.empty:
    st.info("No vocabulary in library yet. Upload a CSV above to begin.")
    st.stop()

f1, f2, f3, f4 = st.columns(4)
books = sorted(df["book"].dropna().unique().tolist())
sel_book = f1.selectbox("Filter by Book", ["All Books"] + books)
sel_status = f2.selectbox("Filter by Status", ["All", "Unarchived", "Archived"])
sel_type = f3.selectbox("Filter by Type", ["All", "Word", "Collocation", "Phrase", "Idiom"])
search_query = f4.text_input("Search Term or Bangla")

view_df = df.copy()
if sel_book != "All Books":
    view_df = view_df[view_df["book"] == sel_book]
if sel_status != "All":
    view_df = view_df[view_df["status"] == sel_status]
if sel_type != "All":
    view_df = view_df[view_df["type"] == sel_type]
if search_query.strip():
    q = search_query.strip().lower()
    view_df = view_df[
        view_df["term"].str.lower().str.contains(q, na=False)
        | view_df["meaning_bn"].str.lower().str.contains(q, na=False)
    ]

edit_cols = ["id", "book", "term", "meaning_bn", "type", "page", "aliases", "status", "times_tested", "times_wrong"]
editable = view_df[edit_cols].copy()
editable.insert(0, "Delete", False)

edited_df = st.data_editor(
    editable,
    use_container_width=True,
    hide_index=True,
    disabled=["id", "times_tested", "times_wrong"],
    column_config={
        "Delete": st.column_config.CheckboxColumn("Delete", default=False),
        "type": st.column_config.SelectboxColumn("Type", options=["Word", "Collocation", "Phrase", "Idiom"]),
        "status": st.column_config.SelectboxColumn("Status", options=["Unarchived", "Archived"]),
    },
    key="vocab_editor",
)

b1, b2, b3 = st.columns(3)
with b1:
    if st.button("💾 Save Table Edits & Deletions", type="primary", use_container_width=True):
        to_delete = edited_df[edited_df["Delete"] == True]["id"].tolist()
        if to_delete:
            delete_items(to_delete)

        # Detect modified rows among non-deleted items
        orig_indexed = editable.set_index("id")
        updates = []
        for _, row in edited_df[edited_df["Delete"] == False].iterrows():
            rid = int(row["id"])
            orig = orig_indexed.loc[rid]
            diff = {}
            for col in ("book", "term", "meaning_bn", "type", "page", "aliases", "status"):
                new_val = row[col]
                old_val = orig[col]
                if str(new_val) != str(old_val):
                    if col == "page":
                        diff[col] = None if (new_val is None or str(new_val).lower() in {"nan", "none", ""}) else int(float(new_val))
                    else:
                        diff[col] = "" if (new_val is None or str(new_val).lower() == "nan") else str(new_val)
            if "term" in diff:
                diff["term_lower"] = " ".join(diff["term"].split()).lower()
            if diff:
                updates.append((rid, diff))

        if updates:
            bulk_update_items(updates)

        st.success(f"Saved! Updated **{len(updates)}** row(s), deleted **{len(to_delete)}** row(s).")
        st.rerun()

with b2:
    st.download_button(
        label="⬇️ Export Filtered CSV (with Progress)",
        data=export_vocab_csv(view_df, include_progress=True),
        file_name="vocab_backup_with_progress.csv",
        mime="text/csv",
        use_container_width=True,
    )

with b3:
    st.download_button(
        label="⬇️ Export Clean 6-Column CSV",
        data=export_vocab_csv(view_df, include_progress=False),
        file_name="vocab_clean_export.csv",
        mime="text/csv",
        use_container_width=True,
    )

# --- Section 3: Delete Entire Book ---
with st.expander("Danger Zone: Delete an Entire Book"):
    del_book = st.selectbox("Select Book to Delete", books, key="del_book_select")
    confirm = st.checkbox(f"I confirm I want to permanently delete all vocabulary for '{del_book}'")
    if st.button("Delete Book Permanently", disabled=not confirm):
        delete_book(del_book)
        st.success(f"Deleted all entries for '{del_book}'.")
        st.rerun()
