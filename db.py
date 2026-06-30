"""SQLite audit log for Provenance Guard.

Every submission writes one structured row here before the API responds, so no
decision goes unrecorded (see planning.md > Architecture > Narrative). Each row
carries the full decision: both individual signal scores, the combined
confidence, the attribution/label, the status, and — once a creator appeals —
their reasoning and the appeal timestamp.
"""

import json
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).with_name("audit_log.db")

# Columns surfaced by GET /log (text is omitted to keep the response compact).
# `label_variant` is the short variant key (ai_generated / uncertain /
# human_written); the full display text is generated on demand from it.
_LOG_COLUMNS = (
    "content_id, creator_id, attribution, confidence, llm_score, "
    "stylometric_score, label_variant, status, appeal_reasoning, appealed_at, "
    "timestamp"
)


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_column(conn, name, decl):
    """Add a column to an existing audit_log table if it isn't there yet.

    Lets the schema evolve across milestones without dropping a dev database.
    """
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(audit_log)")}
    if name not in existing:
        conn.execute(f"ALTER TABLE audit_log ADD COLUMN {name} {decl}")


def init_db():
    """Create the audit table (and backfill newer columns) if needed."""
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                content_id        TEXT PRIMARY KEY,
                creator_id        TEXT NOT NULL,
                text              TEXT NOT NULL,
                attribution       TEXT NOT NULL,
                confidence        REAL NOT NULL,
                llm_score         REAL NOT NULL,
                stylometric_score REAL,
                label_variant     TEXT,
                status            TEXT NOT NULL,
                appeal_reasoning  TEXT,
                appealed_at       TEXT,
                timestamp         TEXT NOT NULL
            )
            """
        )
        # Backfill for databases created by earlier milestones.
        _ensure_column(conn, "label_variant", "TEXT")
        _ensure_column(conn, "appeal_reasoning", "TEXT")
        _ensure_column(conn, "appealed_at", "TEXT")


def write_entry(entry):
    """Insert one submission audit entry. `entry` is a dict of column values."""
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO audit_log (
                content_id, creator_id, text, attribution, confidence,
                llm_score, stylometric_score, label_variant, status, timestamp
            ) VALUES (
                :content_id, :creator_id, :text, :attribution, :confidence,
                :llm_score, :stylometric_score, :label_variant, :status, :timestamp
            )
            """,
            {"stylometric_score": None, "label_variant": None, **entry},
        )


def get_entry(content_id):
    """Return the full row for one content_id as a dict, or None if absent."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM audit_log WHERE content_id = ?", (content_id,)
        ).fetchone()
    return dict(row) if row else None


def record_appeal(content_id, reasoning, appealed_at):
    """Flip status to under_review and attach the creator's appeal reasoning."""
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE audit_log
            SET status = 'under_review',
                appeal_reasoning = ?,
                appealed_at = ?
            WHERE content_id = ?
            """,
            (reasoning, appealed_at, content_id),
        )


def get_recent_entries(limit=20):
    """Return the most recent entries as a list of dicts, newest first."""
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM audit_log "
            "ORDER BY timestamp DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


if __name__ == "__main__":
    init_db()
    print(f"Initialized audit log at {DB_PATH}")
    print(json.dumps(get_recent_entries(), indent=2))
