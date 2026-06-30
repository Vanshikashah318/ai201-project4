"""Provenance Guard — Flask API.

Endpoints:
  - POST /submit : run Signal 1 (Groq) + Signal 2 (stylometric), blend into a
    calibrated confidence score, generate the transparency label, record the
    decision in the audit log, and return it. Rate limit: 10/min per IP.
  - POST /appeal : a creator contests a classification by content_id; flips the
    status to under_review and logs their reasoning. Rate limit: 5/hour per IP.
  - GET  /log    : recent audit-log entries as JSON. Rate limit: 30/min per IP.
"""

import uuid
from datetime import datetime, timezone

from flask import Flask, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

import db
from labels import generate_label
from scoring import combine_signals
from signals import groq_signal, stylometric_signal

app = Flask(__name__)
db.init_db()

# In-memory rate limiting (per client IP). Limits per planning.md > Rate
# Limiting; in-memory storage is fine for local dev / grading.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)


def _now_iso():
    """UTC timestamp, millisecond precision, trailing Z (e.g. ...123Z)."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute")
def submit():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "request body must be a JSON object"}), 400

    text = data.get("text")
    creator_id = data.get("creator_id")

    if not isinstance(text, str) or not text.strip():
        return jsonify({"error": "field 'text' is required and must be a non-empty string"}), 400
    if not isinstance(creator_id, str) or not creator_id.strip():
        return jsonify({"error": "field 'creator_id' is required and must be a non-empty string"}), 400

    # --- Signal 1: Groq LLM semantic classification ---
    signal1 = groq_signal(text)
    groq_score = signal1["groq_score"]

    # --- Signal 2: Stylometric heuristics ---
    signal2 = stylometric_signal(text)
    stylometric_score = signal2["stylometric_score"]

    # --- Confidence scorer: weighted blend + short-text adjustment ---
    scored = combine_signals(groq_score, stylometric_score, signal2["word_count"])
    confidence = scored["confidence"]
    attribution = scored["attribution"]

    # --- Transparency label: maps confidence -> one of three variants ---
    label = generate_label(confidence)

    content_id = str(uuid.uuid4())
    timestamp = _now_iso()

    db.write_entry(
        {
            "content_id": content_id,
            "creator_id": creator_id,
            "text": text,
            "attribution": attribution,
            "confidence": confidence,
            "llm_score": groq_score,
            "stylometric_score": stylometric_score,
            "label_variant": label["variant"],  # short key; full text is in the response
            "status": "classified",
            "timestamp": timestamp,
        }
    )

    return jsonify(
        {
            "content_id": content_id,
            "creator_id": creator_id,
            "attribution": attribution,
            "confidence": confidence,
            "label": label["text"],
            "label_variant": label["variant"],
            "low_data_warning": scored["low_data_warning"],
            "signals": {
                "groq_score": groq_score,
                "groq_reasoning": signal1["reasoning"],
                "stylometric_score": stylometric_score,
                "stylometric_metrics": signal2["metrics"],
                "weights": scored["weights"],
            },
            "timestamp": timestamp,
        }
    )


@app.route("/appeal", methods=["POST"])
@limiter.limit("5 per hour")
def appeal():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "request body must be a JSON object"}), 400

    content_id = data.get("content_id")
    # Accept the milestone's `creator_reasoning`, or planning.md's `reasoning`.
    reasoning = data.get("creator_reasoning") or data.get("reasoning")
    creator_id = data.get("creator_id")  # optional; validated only if provided

    if not isinstance(content_id, str) or not content_id.strip():
        return jsonify({"error": "field 'content_id' is required"}), 400
    if not isinstance(reasoning, str) or not reasoning.strip():
        return jsonify({"error": "field 'creator_reasoning' is required"}), 400

    original = db.get_entry(content_id)
    if original is None:
        return jsonify({"error": f"no submission found for content_id {content_id}"}), 404

    # If a creator_id is supplied, it must match the original submitter.
    if creator_id is not None and creator_id != original["creator_id"]:
        return jsonify({"error": "creator_id does not match the original submitter"}), 403

    db.record_appeal(content_id, reasoning, _now_iso())

    return jsonify(
        {
            "content_id": content_id,
            "status": "under_review",
            "message": "Your appeal has been received and will be reviewed by a human moderator.",
        }
    )


@app.route("/log", methods=["GET"])
@limiter.limit("30 per minute")
def log():
    return jsonify({"entries": db.get_recent_entries()})


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
