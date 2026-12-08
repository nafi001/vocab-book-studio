import random
from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from utils.db import (
    bulk_update_items,
    fetch_all_vocab,
    get_backend_label,
    init_db,
)

st.set_page_config(page_title="MCQ Exam", page_icon="📝", layout="wide")
init_db()

st.sidebar.caption(f"Storage: **{get_backend_label()}**")
st.title("📝 MCQ Exam & Retention Audit")
st.caption(
    "Test yourself on Archived, Unarchived, or All vocabulary. "
    "Any Archived word answered incorrectly is automatically unarchived and returned to Flashcards."
)

df = fetch_all_vocab()
if len(df) < 4:
    st.warning("You need at least **4 vocabulary items** in your library to generate 4-option MCQ exams.")
    st.stop()

all_books = sorted(df["book"].dropna().unique().tolist())
all_types = ["Word", "Collocation", "Phrase", "Idiom"]


def build_mcq_questions(
    pool_df: pd.DataFrame,
    full_df: pd.DataFrame,
    num_q: int,
    direction: str,
    order_mode: str,
) -> list[dict]:
    work_df = pool_df.copy()

    if order_mode == "Oldest Reviewed First":
        work_df["_sort_dt"] = pd.to_datetime(work_df["last_reviewed_at"], errors="coerce", utc=True)
        work_df = work_df.sort_values(by="_sort_dt", ascending=True, na_position="first")
    else:
        work_df = work_df.sample(frac=1.0)

    selected = work_df.head(num_q).to_dict("records")
    questions: list[dict] = []

    answer_field = "meaning_bn" if direction == "English → Bangla" else "term"
    prompt_field = "term" if direction == "English → Bangla" else "meaning_bn"

    for item in selected:
        correct_ans = str(item[answer_field]).strip()
        item_id = int(item["id"])
        item_type = str(item["type"])
        item_book = str(item["book"])

        # Smart distractor selection: same Type -> same Book -> entire library
        same_type = full_df[
            (full_df["id"] != item_id)
            & (full_df["type"] == item_type)
            & (full_df[answer_field].str.strip() != correct_ans)
        ][answer_field].dropna().unique().tolist()

        same_book = full_df[
            (full_df["id"] != item_id)
            & (full_df["book"] == item_book)
            & (full_df[answer_field].str.strip() != correct_ans)
        ][answer_field].dropna().unique().tolist()

        all_others = full_df[
            (full_df["id"] != item_id)
            & (full_df[answer_field].str.strip() != correct_ans)
        ][answer_field].dropna().unique().tolist()

        distractors: list[str] = []
        for candidate_pool in (same_type, same_book, all_others):
            remaining = [c for c in candidate_pool if c not in distractors]
            random.shuffle(remaining)
            needed = 3 - len(distractors)
            if needed > 0:
                distractors.extend(remaining[:needed])
            if len(distractors) == 3:
                break

        options = distractors + [correct_ans]
        random.shuffle(options)

        questions.append(
            {
                "id": item_id,
                "book": item_book,
                "type": item_type,
                "term": item["term"],
                "meaning_bn": item["meaning_bn"],
                "status_before": item["status"],
                "times_tested": int(item["times_tested"]),
                "times_wrong": int(item["times_wrong"]),
                "times_relearned": int(item["times_relearned"]),
                "prompt": str(item[prompt_field]),
                "correct": correct_ans,
                "options": options,
            }
        )
    return questions


# --- Sidebar Exam Builder ---
st.sidebar.subheader("Exam Configuration")
pool_choice = st.sidebar.radio(
    "Word Pool",
    ["Archived Only (Retention Check)", "Unarchived Only", "All Words"],
)
selected_books = st.sidebar.multiselect("Books", options=all_books, default=all_books)
selected_types = st.sidebar.multiselect("Types", options=all_types, default=all_types)
direction = st.sidebar.radio("Question Direction", ["English → Bangla", "Bangla → English"])
order_mode = st.sidebar.selectbox("Selection Order", ["Random", "Oldest Reviewed First"])

pool_df = df[df["book"].isin(selected_books) & df["type"].isin(selected_types)].copy()
if pool_choice == "Archived Only (Retention Check)":
    pool_df = pool_df[pool_df["status"] == "Archived"]
elif pool_choice == "Unarchived Only":
    pool_df = pool_df[pool_df["status"] == "Unarchived"]

available_count = len(pool_df)
st.sidebar.info(f"Matching terms available: **{available_count}**")

if available_count > 0:
    num_questions = st.sidebar.number_input(
        "Number of Questions",
        min_value=1,
        max_value=available_count,
        value=min(20, available_count),
    )
    if st.sidebar.button("Start New Exam", type="primary", use_container_width=True):
        st.session_state["exam_questions"] = build_mcq_questions(
            pool_df=pool_df,
            full_df=df,
            num_q=int(num_questions),
            direction=direction,
            order_mode=order_mode,
        )
        st.session_state["exam_submitted"] = False
        st.session_state["exam_results"] = None
        st.session_state["exam_direction"] = direction
        st.rerun()

if "exam_questions" not in st.session_state:
    st.info("Configure your exam filters in the sidebar and click **Start New Exam**.")
    st.stop()

questions = st.session_state["exam_questions"]
submitted = st.session_state.get("exam_submitted", False)

# --- Active Exam Form ---
if not submitted:
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Noto+Serif+Bengali:wght@400;600&display=swap');
        div[role="radiogroup"] label p {
            font-family: "Noto Serif Bengali", Georgia, serif;
            font-size: 1.05rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    with st.form("mcq_exam_form"):
        user_answers: dict[int, str | None] = {}
        for idx, q in enumerate(questions, start=1):
            st.markdown(f"#### Q{idx}. {q['prompt']}")
            st.caption(f"{q['type']}  •  {q['book']}  •  Current Status: {q['status_before']}")
            user_answers[idx] = st.radio(
                label=f"Select answer for Q{idx}",
                options=q["options"],
                index=None,
                key=f"q_radio_{idx}_{q['id']}",
                label_visibility="collapsed",
            )
            st.divider()

        submit_btn = st.form_submit_button("Submit Exam & Grade", type="primary", use_container_width=True)

    if submit_btn:
        now_iso = datetime.now(timezone.utc).isoformat()
        db_updates: list[tuple[int, dict]] = []
        review_rows = []
        auto_unarchived = []
        correct_count = 0

        for idx, q in enumerate(questions, start=1):
            chosen = user_answers.get(idx)
            is_correct = chosen == q["correct"]
            if is_correct:
                correct_count += 1

            upd = {
                "times_tested": q["times_tested"] + 1,
                "last_reviewed_at": now_iso,
            }

            unarchived_now = False
            if not is_correct:
                upd["times_wrong"] = q["times_wrong"] + 1
                if q["status_before"] == "Archived":
                    upd["status"] = "Unarchived"
                    upd["mastery_level"] = 0
                    upd["times_relearned"] = q["times_relearned"] + 1
                    unarchived_now = True
                    auto_unarchived.append(q)

            db_updates.append((q["id"], upd))
            review_rows.append(
                {
                    "Q#": idx,
                    "Term": q["term"],
                    "Correct Bangla": q["meaning_bn"],
                    "Type": q["type"],
                    "Book": q["book"],
                    "Your Answer": chosen if chosen else "(Skipped)",
                    "Result": "✅ Correct" if is_correct else "❌ Wrong",
                    "Status Change": "Moved to Flashcards" if unarchived_now else q["status_before"],
                }
            )

        bulk_update_items(db_updates)

        st.session_state["exam_submitted"] = True
        st.session_state["exam_results"] = {
            "total": len(questions),
            "correct": correct_count,
            "wrong": len(questions) - correct_count,
            "auto_unarchived": auto_unarchived,
            "review_df": pd.DataFrame(review_rows),
        }
        st.rerun()

# --- Graded Exam Summary ---
else:
    res = st.session_state["exam_results"]
    pct = (res["correct"] / res["total"] * 100.0) if res["total"] else 0.0

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Score", f"{res['correct']} / {res['total']}", f"{pct:.1f}%")
    m2.metric("Correct", res["correct"])
    m3.metric("Wrong / Skipped", res["wrong"])
    m4.metric("Auto-Unarchived", len(res["auto_unarchived"]))

    if res["auto_unarchived"]:
        terms_list = ", ".join(f"**{q['term']}**" for q in res["auto_unarchived"])
        st.warning(
            f"**{len(res['auto_unarchived'])} archived term(s)** were missed and automatically moved back "
            f"to your **Flashcard Learning Queue**: {terms_list}"
        )
    elif res["wrong"] == 0:
        st.balloons()
        st.success("Perfect score! Every single answer was correct.")

    review_df = res["review_df"]
    missed_df = review_df[review_df["Result"] == "❌ Wrong"]

    if not missed_df.empty:
        st.subheader("Missed Questions Review")
        st.dataframe(missed_df, use_container_width=True, hide_index=True)

    with st.expander("Full Exam Answer Sheet", expanded=missed_df.empty):
        st.dataframe(review_df, use_container_width=True, hide_index=True)

    c1, c2 = st.columns(2)
    with c1:
        if st.button("Take Another Exam", type="primary", use_container_width=True):
            del st.session_state["exam_questions"]
            st.session_state["exam_submitted"] = False
            st.rerun()
    with c2:
        if st.button("Go Practice Unarchived Flashcards", use_container_width=True):
            st.switch_page("pages/2_Flashcards.py")
