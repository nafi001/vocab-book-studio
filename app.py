import streamlit as st

from utils.db import fetch_all_vocab, get_backend_label, init_db

st.set_page_config(
    page_title="Vocabulary Book Studio",
    page_icon="📖",
    layout="wide",
)

init_db()

st.sidebar.title("📖 Vocab Book Studio")
st.sidebar.caption(f"Storage: **{get_backend_label()}**")

st.title("📖 Vocabulary Book Studio")
st.markdown(
    "Annotate English books with inline Bangla meanings, train with spaced flashcards, "
    "and audit retention with auto-unarchiving MCQ exams."
)

df = fetch_all_vocab()

total = len(df)
archived = int((df["status"] == "Archived").sum()) if total else 0
unarchived = total - archived
books_count = int(df["book"].nunique()) if total else 0
mastery_pct = (archived / total * 100.0) if total else 0.0

c1, c2, c3, c4 = st.columns(4)
c1.metric("Total Vocabulary", total)
c2.metric("Unarchived (Learning)", unarchived)
c3.metric("Archived (Mastered)", archived, f"{mastery_pct:.1f}%")
c4.metric("Books in Library", books_count)

st.divider()

col_a, col_b, col_c, col_d = st.columns(4)
with col_a:
    st.subheader("1. Book Annotator")
    st.write("Merge a book PDF + vocabulary CSV into a styled bilingual PDF.")
    if st.button("Open Book Annotator", use_container_width=True):
        st.switch_page("pages/1_Book_Annotator.py")

with col_b:
    st.subheader("2. Flashcards")
    st.write("Practice unarchived terms with dynamic round-based re-queuing.")
    if st.button("Open Flashcards", use_container_width=True):
        st.switch_page("pages/2_Flashcards.py")

with col_c:
    st.subheader("3. MCQ Exam")
    st.write("Test archived or unarchived words; mistakes auto-unarchive.")
    if st.button("Open MCQ Exam", use_container_width=True):
        st.switch_page("pages/3_MCQ_Exam.py")

with col_d:
    st.subheader("4. Vocab Manager")
    st.write("Upload CSVs, edit entries, and export UTF-8 backups.")
    if st.button("Open Vocab Manager", use_container_width=True):
        st.switch_page("pages/4_Vocab_Manager.py")

if total > 0:
    st.divider()
    left, right = st.columns(2)
    with left:
        st.subheader("Progress by Book")
        summary = (
            df.groupby("book")
            .agg(
                Total=("id", "count"),
                Archived=("status", lambda s: (s == "Archived").sum()),
                Unarchived=("status", lambda s: (s == "Unarchived").sum()),
            )
            .reset_index()
            .rename(columns={"book": "Book"})
        )
        st.dataframe(summary, use_container_width=True, hide_index=True)

    with right:
        st.subheader("Most Forgotten / Re-learned Terms")
        stubborn = df[(df["times_wrong"] > 0) | (df["times_relearned"] > 0)].sort_values(
            by=["times_relearned", "times_wrong"], ascending=False
        )
        if stubborn.empty:
            st.info("No missed exam words yet. Take an MCQ exam to track retention.")
        else:
            st.dataframe(
                stubborn[["book", "term", "meaning_bn", "status", "times_wrong", "times_relearned"]].head(10),
                use_container_width=True,
                hide_index=True,
            )
else:
    st.info("Your library is empty. Upload a vocabulary CSV in **Vocab Manager** or **Book Annotator** to get started.")
