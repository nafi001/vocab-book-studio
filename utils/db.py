from __future__ import annotations

import io
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import streamlit as st

try:
    from supabase import Client, create_client
except ImportError:
    Client = None
    create_client = None

LOCAL_DB_PATH = "vocab_local.db"
VALID_TYPES = {"word": "Word", "collocation": "Collocation", "phrase": "Phrase", "idiom": "Idiom"}
VALID_STATUSES = {"unarchived": "Unarchived", "archived": "Archived"}

ALL_COLUMNS = [
    "id",
    "book",
    "term",
    "term_lower",
    "meaning_bn",
    "type",
    "page",
    "aliases",
    "status",
    "mastery_level",
    "times_tested",
    "times_wrong",
    "times_relearned",
    "last_reviewed_at",
    "created_at",
]


def _get_secret(key: str) -> str | None:
    try:
        if key in st.secrets:
            val = str(st.secrets[key]).strip()
            return val if val else None
    except Exception:
        pass
    val = os.getenv(key, "").strip()
    return val if val else None


def is_supabase_configured() -> bool:
    return bool(_get_secret("SUPABASE_URL") and _get_secret("SUPABASE_KEY") and create_client is not None)


@st.cache_resource
def _get_supabase_client() -> Any:
    url = _get_secret("SUPABASE_URL")
    key = _get_secret("SUPABASE_KEY")
    return create_client(url, key)


def get_backend_label() -> str:
    if is_supabase_configured():
        return "Supabase PostgreSQL (Cloud Persistent)"
    return "Local SQLite (Temporary on Cloud — export CSV backups)"


def init_db() -> None:
    if is_supabase_configured():
        return
    with sqlite3.connect(LOCAL_DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vocab_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book TEXT NOT NULL,
                term TEXT NOT NULL,
                term_lower TEXT NOT NULL,
                meaning_bn TEXT NOT NULL,
                type TEXT NOT NULL DEFAULT 'Word',
                page INTEGER,
                aliases TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Unarchived',
                mastery_level INTEGER NOT NULL DEFAULT 0,
                times_tested INTEGER NOT NULL DEFAULT 0,
                times_wrong INTEGER NOT NULL DEFAULT 0,
                times_relearned INTEGER NOT NULL DEFAULT 0,
                last_reviewed_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(book, term_lower)
            )
            """
        )
        conn.commit()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_type(val: Any) -> str:
    cleaned = str(val or "").strip().lower()
    return VALID_TYPES.get(cleaned, "Word")


def _normalize_status(val: Any) -> str:
    cleaned = str(val or "").strip().lower()
    return VALID_STATUSES.get(cleaned, "Unarchived")


def _safe_int(val: Any, default: int | None = None) -> int | None:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return default
    text = str(val).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return default
    try:
        return int(float(text))
    except ValueError:
        return default


def parse_uploaded_csv(file_obj: Any, default_book: str = "") -> tuple[pd.DataFrame, list[str]]:
    """Parse an uploaded CSV file into standardized vocabulary columns."""
    warnings: list[str] = []
    raw_bytes = file_obj.getvalue() if hasattr(file_obj, "getvalue") else file_obj.read()

    df = None
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            df = pd.read_csv(io.BytesIO(raw_bytes), encoding=enc, dtype=str)
            break
        except Exception:
            continue
    if df is None:
        raise ValueError("Could not decode CSV. Save it as UTF-8 CSV and retry.")

    df.columns = [str(c).strip() for c in df.columns]
    col_map = {c.lower().replace(" ", "_"): c for c in df.columns}

    term_col = col_map.get("term") or col_map.get("word") or col_map.get("vocabulary")
    meaning_col = col_map.get("meaning_bn") or col_map.get("meaning") or col_map.get("bangla")
    book_col = col_map.get("book")
    type_col = col_map.get("type") or col_map.get("category")
    page_col = col_map.get("page")
    aliases_col = col_map.get("aliases") or col_map.get("alias") or col_map.get("inflections")

    # Optional progress columns (for restoring exported backups)
    status_col = col_map.get("status")
    mastery_col = col_map.get("mastery_level")
    tested_col = col_map.get("times_tested")
    wrong_col = col_map.get("times_wrong")
    relearned_col = col_map.get("times_relearned")

    if not term_col or not meaning_col:
        raise ValueError("CSV must contain at least 'Term' and 'Meaning_BN' columns.")

    if not book_col and not default_book.strip():
        warnings.append("No 'Book' column found; rows will be assigned to 'Untitled Book'.")

    records = []
    skipped = 0
    for _, row in df.iterrows():
        term = str(row.get(term_col, "") or "").strip()
        meaning = str(row.get(meaning_col, "") or "").strip()
        if not term or term.lower() == "nan" or not meaning or meaning.lower() == "nan":
            skipped += 1
            continue

        book = str(row.get(book_col, "") or "").strip() if book_col else ""
        if not book or book.lower() == "nan":
            book = default_book.strip() or "Untitled Book"

        aliases = str(row.get(aliases_col, "") or "").strip() if aliases_col else ""
        if aliases.lower() == "nan":
            aliases = ""

        rec = {
            "book": book,
            "term": term,
            "term_lower": " ".join(term.split()).lower(),
            "meaning_bn": meaning,
            "type": _normalize_type(row.get(type_col) if type_col else "Word"),
            "page": _safe_int(row.get(page_col), default=None) if page_col else None,
            "aliases": aliases,
        }

        if status_col and str(row.get(status_col, "") or "").strip().lower() in VALID_STATUSES:
            rec["status"] = _normalize_status(row.get(status_col))
        if mastery_col:
            m = _safe_int(row.get(mastery_col), default=None)
            if m is not None:
                rec["mastery_level"] = m
        if tested_col:
            rec["times_tested"] = _safe_int(row.get(tested_col), default=0)
        if wrong_col:
            rec["times_wrong"] = _safe_int(row.get(wrong_col), default=0)
        if relearned_col:
            rec["times_relearned"] = _safe_int(row.get(relearned_col), default=0)

        records.append(rec)

    if skipped:
        warnings.append(f"Skipped {skipped} empty/incomplete rows.")

    parsed_df = pd.DataFrame(records)
    if not parsed_df.empty:
        before = len(parsed_df)
        parsed_df = parsed_df.drop_duplicates(subset=["book", "term_lower"], keep="first").reset_index(drop=True)
        dupes = before - len(parsed_df)
        if dupes:
            warnings.append(f"Removed {dupes} duplicate (Book, Term) rows inside the uploaded CSV.")

    return parsed_df, warnings


def fetch_all_vocab() -> pd.DataFrame:
    init_db()
    if is_supabase_configured():
        client = _get_supabase_client()
        all_rows: list[dict] = []
        page_size = 1000
        offset = 0
        while True:
            resp = (
                client.table("vocab_items")
                .select("*")
                .order("id", desc=False)
                .range(offset, offset + page_size - 1)
                .execute()
            )
            batch = resp.data or []
            all_rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size
        df = pd.DataFrame(all_rows)
    else:
        with sqlite3.connect(LOCAL_DB_PATH) as conn:
            df = pd.read_sql_query("SELECT * FROM vocab_items ORDER BY id ASC", conn)

    if df.empty:
        return pd.DataFrame(columns=ALL_COLUMNS)

    for col in ALL_COLUMNS:
        if col not in df.columns:
            df[col] = None

    df["aliases"] = df["aliases"].fillna("")
    df["status"] = df["status"].fillna("Unarchived")
    df["type"] = df["type"].fillna("Word")
    for int_col in ("mastery_level", "times_tested", "times_wrong", "times_relearned"):
        df[int_col] = pd.to_numeric(df[int_col], errors="coerce").fillna(0).astype(int)
    return df[ALL_COLUMNS]


def upsert_vocab_df(df: pd.DataFrame, overwrite_progress: bool = False) -> dict[str, int]:
    """Insert new terms and update definitions without erasing existing learning progress."""
    init_db()
    if df.empty:
        return {"inserted": 0, "updated": 0}

    existing_df = fetch_all_vocab()
    existing_keys = {}
    if not existing_df.empty:
        for _, r in existing_df.iterrows():
            existing_keys[(str(r["book"]), str(r["term_lower"]))] = int(r["id"])

    to_insert = []
    to_update = []
    now = _utc_now_iso()

    for _, row in df.iterrows():
        key = (str(row["book"]), str(row["term_lower"]))
        has_backup_status = "status" in row and pd.notna(row["status"])

        if key in existing_keys:
            upd = {
                "term": str(row["term"]),
                "meaning_bn": str(row["meaning_bn"]),
                "type": str(row["type"]),
                "page": _safe_int(row.get("page"), default=None),
                "aliases": str(row.get("aliases") or ""),
            }
            if overwrite_progress and has_backup_status:
                upd["status"] = str(row["status"])
                if "mastery_level" in row and pd.notna(row["mastery_level"]):
                    upd["mastery_level"] = int(row["mastery_level"])
                if "times_tested" in row and pd.notna(row["times_tested"]):
                    upd["times_tested"] = int(row["times_tested"])
                if "times_wrong" in row and pd.notna(row["times_wrong"]):
                    upd["times_wrong"] = int(row["times_wrong"])
                if "times_relearned" in row and pd.notna(row["times_relearned"]):
                    upd["times_relearned"] = int(row["times_relearned"])
            to_update.append((existing_keys[key], upd))
        else:
            ins = {
                "book": str(row["book"]),
                "term": str(row["term"]),
                "term_lower": str(row["term_lower"]),
                "meaning_bn": str(row["meaning_bn"]),
                "type": str(row["type"]),
                "page": _safe_int(row.get("page"), default=None),
                "aliases": str(row.get("aliases") or ""),
                "status": str(row["status"]) if has_backup_status else "Unarchived",
                "mastery_level": int(row["mastery_level"]) if ("mastery_level" in row and pd.notna(row["mastery_level"])) else 0,
                "times_tested": int(row["times_tested"]) if ("times_tested" in row and pd.notna(row["times_tested"])) else 0,
                "times_wrong": int(row["times_wrong"]) if ("times_wrong" in row and pd.notna(row["times_wrong"])) else 0,
                "times_relearned": int(row["times_relearned"]) if ("times_relearned" in row and pd.notna(row["times_relearned"])) else 0,
                "created_at": now,
            }
            to_insert.append(ins)

    if is_supabase_configured():
        client = _get_supabase_client()
        # Batch insert in chunks of 200
        for i in range(0, len(to_insert), 200):
            client.table("vocab_items").insert(to_insert[i : i + 200]).execute()
        for item_id, upd in to_update:
            client.table("vocab_items").update(upd).eq("id", item_id).execute()
    else:
        with sqlite3.connect(LOCAL_DB_PATH) as conn:
            for ins in to_insert:
                conn.execute(
                    """
                    INSERT INTO vocab_items
                    (book, term, term_lower, meaning_bn, type, page, aliases, status,
                     mastery_level, times_tested, times_wrong, times_relearned, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ins["book"],
                        ins["term"],
                        ins["term_lower"],
                        ins["meaning_bn"],
                        ins["type"],
                        ins["page"],
                        ins["aliases"],
                        ins["status"],
                        ins["mastery_level"],
                        ins["times_tested"],
                        ins["times_wrong"],
                        ins["times_relearned"],
                        ins["created_at"],
                    ),
                )
            for item_id, upd in to_update:
                cols = ", ".join(f"{k} = ?" for k in upd.keys())
                vals = list(upd.values()) + [item_id]
                conn.execute(f"UPDATE vocab_items SET {cols} WHERE id = ?", vals)
            conn.commit()

    return {"inserted": len(to_insert), "updated": len(to_update)}


def update_item(item_id: int, updates: dict[str, Any]) -> None:
    init_db()
    if not updates:
        return
    if is_supabase_configured():
        client = _get_supabase_client()
        client.table("vocab_items").update(updates).eq("id", int(item_id)).execute()
    else:
        with sqlite3.connect(LOCAL_DB_PATH) as conn:
            cols = ", ".join(f"{k} = ?" for k in updates.keys())
            vals = list(updates.values()) + [int(item_id)]
            conn.execute(f"UPDATE vocab_items SET {cols} WHERE id = ?", vals)
            conn.commit()


def bulk_update_items(id_to_updates: list[tuple[int, dict[str, Any]]]) -> None:
    init_db()
    if not id_to_updates:
        return
    if is_supabase_configured():
        client = _get_supabase_client()
        for item_id, upd in id_to_updates:
            client.table("vocab_items").update(upd).eq("id", int(item_id)).execute()
    else:
        with sqlite3.connect(LOCAL_DB_PATH) as conn:
            for item_id, upd in id_to_updates:
                cols = ", ".join(f"{k} = ?" for k in upd.keys())
                vals = list(upd.values()) + [int(item_id)]
                conn.execute(f"UPDATE vocab_items SET {cols} WHERE id = ?", vals)
            conn.commit()


def delete_items(item_ids: list[int]) -> None:
    init_db()
    if not item_ids:
        return
    if is_supabase_configured():
        client = _get_supabase_client()
        client.table("vocab_items").delete().in_("id", [int(i) for i in item_ids]).execute()
    else:
        with sqlite3.connect(LOCAL_DB_PATH) as conn:
            placeholders = ",".join("?" for _ in item_ids)
            conn.execute(f"DELETE FROM vocab_items WHERE id IN ({placeholders})", [int(i) for i in item_ids])
            conn.commit()


def delete_book(book_name: str) -> None:
    init_db()
    if is_supabase_configured():
        client = _get_supabase_client()
        client.table("vocab_items").delete().eq("book", book_name).execute()
    else:
        with sqlite3.connect(LOCAL_DB_PATH) as conn:
            conn.execute("DELETE FROM vocab_items WHERE book = ?", (book_name,))
            conn.commit()


def export_vocab_csv(df: pd.DataFrame, include_progress: bool = True) -> bytes:
    out = pd.DataFrame()
    out["Book"] = df["book"]
    out["Term"] = df["term"]
    out["Meaning_BN"] = df["meaning_bn"]
    out["Type"] = df["type"]
    out["Page"] = df["page"].apply(lambda x: "" if pd.isna(x) else int(x))
    out["Aliases"] = df["aliases"].fillna("")
    if include_progress:
        out["status"] = df["status"]
        out["mastery_level"] = df["mastery_level"]
        out["times_tested"] = df["times_tested"]
        out["times_wrong"] = df["times_wrong"]
        out["times_relearned"] = df["times_relearned"]
    return out.to_csv(index=False).encode("utf-8-sig")


def get_sample_csv_bytes() -> bytes:
    sample = pd.DataFrame(
        [
            {
                "Book": "Getting to Yes",
                "Term": "outrageously",
                "Meaning_BN": "অস্বাভাবিক ও অযৌক্তিকভাবে",
                "Type": "Word",
                "Page": 133,
                "Aliases": "",
            },
            {
                "Book": "Getting to Yes",
                "Term": "counter-threats",
                "Meaning_BN": "পাল্টা হুমকি",
                "Type": "Word",
                "Page": 133,
                "Aliases": "counter-threat",
            },
            {
                "Book": "Getting to Yes",
                "Term": "illegitimate",
                "Meaning_BN": "অবৈধ / অন্যায্য",
                "Type": "Word",
                "Page": 133,
                "Aliases": "",
            },
            {
                "Book": "Getting to Yes",
                "Term": "tolerate",
                "Meaning_BN": "সহ্য করা বা মেনে নেওয়া",
                "Type": "Word",
                "Page": 133,
                "Aliases": "tolerates|tolerated|tolerating",
            },
            {
                "Book": "Getting to Yes",
                "Term": "neutralize",
                "Meaning_BN": "নিষ্ক্রিয় বা অকার্যকর করে দেওয়া",
                "Type": "Word",
                "Page": 133,
                "Aliases": "neutralizes|neutralized|neutralizing",
            },
            {
                "Book": "Getting to Yes",
                "Term": "impair your judgment",
                "Meaning_BN": "আপনার বিচারবুদ্ধি ব্যাহত বা দুর্বল করা",
                "Type": "Collocation",
                "Page": 133,
                "Aliases": "impairs your judgment",
            },
        ]
    )
    return sample.to_csv(index=False).encode("utf-8-sig")
