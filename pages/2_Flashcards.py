import random
from datetime import datetime, timezone

import streamlit as st

from utils.db import (
    fetch_all_vocab,
    get_backend_label,
    init_db,
    parse_uploaded_csv,
    update_item,
    upsert_vocab_df,
)

st.set_page_config(page_title="Flashcards", page_icon="🃏", layout="wide")
init_db()

st.sidebar.caption(f"Storage: **{get_backend_label()}**")
st.title("🃏 Spaced Repetition Flashcards")
st.caption("Review unarchived terms. Unknown or slightly known cards return automatically after a few rounds.")

# Optional quick CSV upload directly on the Flashcards page
with st.sidebar.expander("Quick Upload Vocabulary CSV"):
    quick_csv = st.file_uploader("Upload CSV", type=["csv"], key="fc_csv_upload")
    if quick_csv is not None and st.button("Import to Library", use_container_width=True):
        try:
            parsed, warnings = parse_uploaded_csv(quick_csv)
            for w in warnings:
                st.sidebar.warning(w)
            res = upsert_vocab_df(parsed)
            st.sidebar.success(f"Added {res['inserted']} new, updated {res['updated']}.")
            st.rerun()
        except Exception as e:
            st.sidebar.error(str(e))

df = fetch_all_vocab()
if df.empty:
    st.info("No vocabulary found yet. Upload a CSV in the sidebar or in **Vocab Manager**.")
    st.stop()

unarchived_df = df[df["status"] == "Unarchived"].copy()
all_books = sorted(df["book"].dropna().unique().tolist())
all_types = ["Word", "Collocation", "Phrase", "Idiom"]

st.sidebar.subheader("Deck Filters")
selected_books = st.sidebar.multiselect("Books", options=all_books, default=all_books)
selected_types = st.sidebar.multiselect("Types", options=all_types, default=all_types)
shuffle_deck = st.sidebar.checkbox("Shuffle Cards", value=True)

filtered_df = unarchived_df[
    unarchived_df["book"].isin(selected_books) & unarchived_df["type"].isin(selected_types)
]

max_cards = len(filtered_df)
if max_cards == 0:
    st.success("All matching vocabulary is currently **Archived**! Head to **MCQ Exam** to test your memory.")
    st.stop()

session_limit = st.sidebar.number_input(
    "Cards in this session",
    min_value=1,
    max_value=max_cards,
    value=min(30, max_cards),
)

if st.sidebar.button("Start / Reset Session", type="primary", use_container_width=True):
    deck_df = filtered_df.sample(frac=1.0).reset_index(drop=True) if shuffle_deck else filtered_df.reset_index(drop=True)
    deck_records = deck_df.head(int(session_limit)).to_dict("records")
    st.session_state["fc_queue"] = deck_records
    st.session_state["fc_initial_total"] = len(deck_records)
    st.session_state["fc_archived_count"] = 0
    st.session_state["fc_review_turns"] = 0
    st.session_state["fc_revealed"] = False
    st.session_state["fc_last_action"] = ""
    st.rerun()

# Auto-initialize queue on first visit
if "fc_queue" not in st.session_state:
    deck_df = filtered_df.sample(frac=1.0).reset_index(drop=True) if shuffle_deck else filtered_df.reset_index(drop=True)
    deck_records = deck_df.head(int(session_limit)).to_dict("records")
    st.session_state["fc_queue"] = deck_records
    st.session_state["fc_initial_total"] = len(deck_records)
    st.session_state["fc_archived_count"] = 0
    st.session_state["fc_review_turns"] = 0
    st.session_state["fc_revealed"] = False
    st.session_state["fc_last_action"] = ""

queue: list[dict] = st.session_state["fc_queue"]
initial_total = max(st.session_state.get("fc_initial_total", 1), 1)
archived_count = st.session_state.get("fc_archived_count", 0)

# Session Progress
p1, p2, p3 = st.columns(3)
p1.metric("Remaining in Queue", len(queue))
p2.metric("Archived This Session", archived_count)
p3.metric("Total Unarchived in Filter", max_cards)
st.progress(min(archived_count / initial_total, 1.0))

if st.session_state.get("fc_last_action"):
    st.caption(st.session_state["fc_last_action"])

if not queue:
    st.balloons()
    st.success(
        f"Session complete! You archived **{archived_count}** terms in "
        f"**{st.session_state.get('fc_review_turns', 0)}** reviews."
    )
    if st.button("Load Next Batch", type="primary"):
        del st.session_state["fc_queue"]
        st.rerun()
    st.stop()

card = queue[0]

# Flashcard visual styling (includes Noto Serif Bengali for crisp Bangla rendering)
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Serif+Bengali:wght@400;600&display=swap');
    .fc-box {
        border: 1px solid #d0d7de;
        border-radius: 14px;
        padding: 36px 28px;
        text-align: center;
        background: #ffffff;
        box-shadow: 0 4px 14px rgba(0,0,0,0.06);
        margin: 16px auto 22px auto;
        max-width: 720px;
    }
    .fc-meta {
        font-size: 0.9rem;
        color: #57606a;
        margin-bottom: 12px;
    }
    .fc-badge {
        display: inline-block;
        padding: 3px 10px;
        border-radius: 999px;
        background: #f3f4f6;
        color: #24292f;
        font-weight: 600;
        margin-right: 8px;
    }
    .fc-term {
        font-family: Georgia, "Times New Roman", serif;
        font-size: 2.2rem;
        font-weight: 700;
        color: #111827;
        margin: 10px 0 18px 0;
    }
    .fc-meaning {
        font-family: "Noto Serif Bengali", serif;
        font-size: 1.65rem;
        color: #B22222;
        padding-top: 16px;
        border-top: 1px dashed #e5e7eb;
        margin-top: 14px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

page_text = f" • p. {int(card['page'])}" if card.get("page") and str(card["page"]).lower() != "nan" else ""
meaning_html = (
    f'<div class="fc-meaning">{card["meaning_bn"]}</div>'
    if st.session_state["fc_revealed"]
    else '<div style="color:#9ca3af; font-size:0.95rem; margin-top:16px;">Click "Show Meaning" to reveal Bangla meaning</div>'
)

st.markdown(
    f"""
    <div class="fc-box">
        <div class="fc-meta">
            <span class="fc-badge">{card['type']}</span>
            <span>{card['book']}{page_text}</span>
        </div>
        <div class="fc-term">{card['term']}</div>
        {meaning_html}
    </div>
    """,
    unsafe_allow_html=True,
)


def _handle_response(choice: str) -> None:
    current = st.session_state["fc_queue"].pop(0)
    now_iso = datetime.now(timezone.utc).isoformat()
    st.session_state["fc_review_turns"] += 1
    st.session_state["fc_revealed"] = False

    if choice == "cant_remember":
        update_item(int(current["id"]), {"mastery_level": 0, "last_reviewed_at": now_iso})
        gap = min(random.randint(2, 3), len(st.session_state["fc_queue"]))
        st.session_state["fc_queue"].insert(gap, current)
        st.session_state["fc_last_action"] = f"🔁 '{current['term']}' queued again in {gap} card(s)."

    elif choice == "slightly_know":
        update_item(int(current["id"]), {"mastery_level": 1, "last_reviewed_at": now_iso})
        gap = min(random.randint(6, 8), len(st.session_state["fc_queue"]))
        st.session_state["fc_queue"].insert(gap, current)
        st.session_state["fc_last_action"] = f"⏳ '{current['term']}' queued again in {gap} card(s)."

    elif choice == "know":
        update_item(
            int(current["id"]),
            {"status": "Archived", "mastery_level": 2, "last_reviewed_at": now_iso},
        )
        st.session_state["fc_archived_count"] += 1
        st.session_state["fc_last_action"] = f"✅ '{current['term']}' archived!"


_, center_col, _ = st.columns([1, 3, 1])
with center_col:
    if not st.session_state["fc_revealed"]:
        if st.button("👁️ Show Meaning", type="primary", use_container_width=True):
            st.session_state["fc_revealed"] = True
            st.rerun()
    else:
        b1, b2, b3 = st.columns(3)
        with b1:
            if st.button("🔴 Can't remember", use_container_width=True):
                _handle_response("cant_remember")
                st.rerun()
        with b2:
            if st.button("🟡 Slightly know", use_container_width=True):
                _handle_response("slightly_know")
                st.rerun()
        with b3:
            if st.button("🟢 I know the word", type="primary", use_container_width=True):
                _handle_response("know")
                st.rerun()
