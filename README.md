# Provenance Guard

A backend API that classifies submitted text as human-written or AI-generated, scores its confidence in that classification, returns a plain-language transparency label, and gives creators a path to appeal. It is built for creative-writing platforms — poems, short stories, blog posts — where a **false positive (flagging a human's work as AI) carries real reputational harm**, so the whole design leans toward admitting uncertainty rather than over-accusing.

---

## Table of contents

- [Architecture & design decisions](#architecture--design-decisions)
- [Detection signals — what and why](#detection-signals--what-and-why)
- [Confidence scoring — approach and worked examples](#confidence-scoring--approach-and-worked-examples)
- [Transparency labels — the three variants](#transparency-labels--the-three-variants)
- [Appeals workflow](#appeals-workflow)
- [Rate limiting](#rate-limiting)
- [Audit log](#audit-log)
- [API reference](#api-reference)
- [Setup & run](#setup--run)
- [Testing](#testing)
- [Known limitations](#known-limitations)
- [Spec reflection](#spec-reflection)
- [AI usage](#ai-usage)

---

## Architecture & design decisions

A submission flows through two **independent** detection signals, gets combined into a single calibrated confidence score, is mapped to a transparency label, and is written to an audit log **before** the response returns — so no decision goes unrecorded even if the client drops the connection.

```
POST /submit { text, creator_id }
        │
        ▼
  Flask route  ──► validate (required fields, non-empty)
        │
        ├──► Signal 1: Groq LLM  ───────► groq_score (0–1)
        │
        ├──► Signal 2: Stylometric  ────► stylometric_score (0–1)
        │
        ▼
  Confidence scorer  ─► weighted blend (+ short-text adjustment) ─► confidence
        │
        ▼
  Label generator  ──► confidence → one of 3 label variants
        │
        ▼
  Audit logger (SQLite)  ─► content_id, creator_id, text, both signal
        │                    scores, confidence, label_variant, status, timestamp
        ▼
  Response { content_id, attribution, confidence, label (text), label_variant, signals, ... }
```

**Key decisions**

- **Two independent signals, not one.** A semantic signal (does it *read* like AI?) and a structural signal (is it statistically *shaped* like AI?) fail in different ways. Combining them is more robust than trusting either alone.
- **Modular, independently testable units.** `signals.py`, `scoring.py`, and `labels.py` each run standalone (`python signals.py`, etc.) so each piece was verified before being wired into the route. This is how the whole project was built — one signal producing an inspectable result before the next was added.
- **SQLite for the audit log, not print statements.** The appeal flow needs to look up a prior decision by `content_id` and flip its status; a structured store makes that a one-liner and gives a queryable record for the human reviewer.
- **Thresholds defined once.** The band cutoffs (0.35 / 0.65) live in `scoring.py` and are imported by `labels.py`, so the displayed label can never drift from the computed attribution.

**Files**

| File | Role |
|---|---|
| `app.py` | Flask app: `/submit`, `/appeal`, `/log`, `/health`; rate limiting |
| `signals.py` | Signal 1 (Groq) + Signal 2 (stylometric), both standalone-testable |
| `scoring.py` | Weighted-blend confidence scorer + attribution bands |
| `labels.py` | Maps confidence → one of three transparency-label variants |
| `db.py` | SQLite audit-log schema + read/write/appeal helpers |
| `test_endpoint.py`, `test_m5.py`, `test_ratelimit.py` | Verification clients |

---

## Detection signals — what and why

### Signal 1 — LLM semantic classification (Groq, `llama-3.3-70b-versatile`)

**What it measures:** whether the text reads as human or AI at the semantic/stylistic level — coherence, naturalness, register consistency, idea flow. The model is prompted to return strict JSON `{"ai_probability": 0.0–1.0, "reasoning": "..."}` and runs at `temperature=0` for repeatability.

**Why an LLM:** it was trained on both human and AI text and catches subtle patterns a rule-based system misses. It is the **dominant** signal (60% weight) because semantic judgment is richer than surface statistics.

**Blind spot:** a highly polished human writer produces clean, coherent prose — exactly what the LLM associates with AI.

### Signal 2 — Stylometric heuristics (pure Python, no network)

Four sub-metrics, each normalized to `[0,1]` where **1.0 = uniform / AI-like** and **0.0 = variable / human-like**, then combined as a weighted average:

| Sub-metric | Weight | Intuition |
|---|---|---|
| Sentence-length variance | 0.35 | AI tends toward uniform sentence lengths; humans are uneven |
| Type-token ratio (TTR) | 0.30 | AI reuses vocabulary more uniformly; humans are idiosyncratic |
| Punctuation density | 0.20 | Humans use dashes/ellipses/`;:()` more than default AI |
| Paragraph-length variance | 0.15 | AI outputs are more evenly structured |

**Why these weights:** sentence variance and TTR are the most reliable on single-paragraph text, so they carry the most weight; paragraph variance is often undefined (one paragraph → neutral 0.5) so it carries the least.

**Blind spot:** intentionally structured human writing (sonnets, formal essays) is uniform *by design* and scores AI-like. Texts under ~100 words don't have enough data for reliable variance — see [Known limitations](#known-limitations).

---

## Confidence scoring — approach and worked examples

Both signals output `0.0` (human) → `1.0` (AI). They are combined by **weighted average**:

```
confidence = 0.6 × groq_score + 0.4 × stylometric_score
```

**Why 60/40:** the LLM captures semantic coherence (a holistic read); stylometrics corroborates but false-positives on structured human writing, so it gets less weight.

**Short-text adjustment** — for text under 100 words, stylometrics is unreliable, so it is down-weighted further and a `low_data_warning` flag is set:

```
confidence = 0.8 × groq_score + 0.2 × stylometric_score   # if word_count < 100
```

**Attribution bands** (the uncertain band is deliberately ~30 points wide because false positives are worse than false negatives here):

| Confidence | Attribution | Label variant |
|---|---|---|
| 0.00 – 0.35 | `likely_human` | Appears Human-Written |
| 0.36 – 0.64 | `uncertain` | Attribution Unclear |
| 0.65 – 1.00 | `likely_ai` | AI-Generated Content Detected |

### Worked example A — high confidence (AI)

Input (clean, structured essay):

> *"Artificial intelligence represents a transformative paradigm shift in modern society. It is important to note that while the benefits of AI are numerous, it is equally essential to consider the ethical implications. Furthermore, stakeholders across various sectors must collaborate to ensure responsible deployment."*

Actual `/submit` response (abridged):

```json
{
  "attribution": "likely_ai",
  "confidence": 0.8007,
  "label_variant": "ai_generated",
  "low_data_warning": true,
  "signals": {
    "groq_score": 0.9,
    "groq_reasoning": "The passage exhibits polished and uniform prose with a generic tone, lacking distinct voice or idiosyncratic expressions, which is characteristic of AI-generated text.",
    "stylometric_score": 0.4037,
    "weights": { "groq": 0.8, "stylometric": 0.2 }
  }
}
```

### Worked example B — low confidence (human)

Input (casual blog post with informal tone):

> *"ok so i finally tried that new ramen place downtown and honestly? underwhelming. the broth was fine but they put WAY too much sodium in it and i was thirsty for like three hours after..."*

Actual `/submit` response (abridged):

```json
{
  "attribution": "likely_human",
  "confidence": 0.215,
  "label_variant": "human_written",
  "low_data_warning": true,
  "signals": {
    "groq_score": 0.2,
    "groq_reasoning": "The passage exhibits informal, conversational language and includes personal, subjective opinions and experiences, which are characteristic of human writing.",
    "stylometric_score": 0.275,
    "weights": { "groq": 0.8, "stylometric": 0.2 }
  }
}
```

**Meaningful variation:** the same pipeline produces **0.8007** vs **0.215** on the two inputs above — not a constant.

The full calibration run uses four deliberately chosen inputs (one clear AI, one clear human, two borderline). They are defined as `TEST_INPUTS` in **`scoring.py`** and reproduced verbatim below; run it with:

```bash
./.venv/bin/python scoring.py     # no server needed — runs both signals + the scorer
```

| Key | Input text (defined in `scoring.py`) |
|---|---|
| `clearly_ai` | "Artificial intelligence represents a transformative paradigm shift in modern society. It is important to note that while the benefits of AI are numerous, it is equally essential to consider the ethical implications. Furthermore, stakeholders across various sectors must collaborate to ensure responsible deployment." |
| `clearly_human` | "ok so i finally tried that new ramen place downtown and honestly? underwhelming. the broth was fine but they put WAY too much sodium in it and i was thirsty for like three hours after. my friend got the spicy version and said it was better. probably won't go back unless someone drags me there" |
| `borderline_formal_human` | "The relationship between monetary policy and asset price inflation has been extensively studied in the literature. Central banks face a fundamental tension between their mandate for price stability and the unintended consequences of prolonged low interest rates on equity and real estate valuations." |
| `borderline_edited_ai` | "I've been thinking a lot about remote work lately. There are genuine tradeoffs — flexibility and no commute on one side, isolation and blurred work-life boundaries on the other. Studies show productivity varies widely by individual and role type." |

Actual output of that run:

```
                   input   groq stylo  conf  band
------------------------------------------------------------
              clearly_ai   0.90  0.40  0.80  likely_ai
           clearly_human   0.20  0.28  0.21  likely_human
 borderline_formal_human   0.80  0.48  0.74  likely_ai     ← see Known limitations
    borderline_edited_ai   0.40  0.34  0.39  uncertain
```

(The same four inputs are also exercised end-to-end through the live `/submit` endpoint by `test_endpoint.py`.)

---

## Transparency labels — the three variants

The label returned by `/submit` **changes with the confidence score**. Each variant has a short **key** (`label_variant`, also what the audit log stores) and the full **display text** (the `label` field in the response). `{score}` is the AI-confidence percentage for the AI and Uncertain variants, and the **human-side** percentage for the Human variant.

| Confidence band | `label_variant` key | Display text |
|---|---|---|
| ≥ 0.65 | `ai_generated` | ⚠️ AI-Generated Content Detected (below) |
| 0.36 – 0.64 | `uncertain` | 🔍 Attribution Unclear (below) |
| ≤ 0.35 | `human_written` | ✅ Appears Human-Written (below) |

Exact display text for each:

### High-confidence AI — `confidence ≥ 0.65` — variant key `ai_generated`

```
⚠️ AI-Generated Content Detected
Our system found patterns strongly associated with AI-generated writing in this submission (confidence: {score}%). This content has been flagged for review.
If you wrote this yourself, you can contest this decision — your appeal will be reviewed by a human.
```

### Uncertain — `0.36 ≤ confidence ≤ 0.64` — variant key `uncertain`

```
🔍 Attribution Unclear
Our system could not confidently determine whether this content was written by a human or generated by AI (confidence: {score}%). No action has been taken.
If you believe this assessment is inaccurate, you can submit an appeal with additional context.
```

### High-confidence human — `confidence ≤ 0.35` — variant key `human_written`

```
✅ Appears Human-Written
Our system found no strong indicators of AI-generated content in this submission (confidence: {score}% human). This label does not guarantee human authorship.
```

**Real rendered example** (the low-confidence submission above, confidence 0.215 → `78% human`):

```
✅ Appears Human-Written
Our system found no strong indicators of AI-generated content in this submission (confidence: 78% human). This label does not guarantee human authorship.
```

**Design notes:** every label shows the score so readers understand it is probabilistic; the AI label names the appeal path so creators never feel stuck; the human label includes a caveat ("does not guarantee"); language is non-accusatory ("patterns associated with," not "you used AI").

---

## Appeals workflow

`POST /appeal` lets a creator contest a classification. The endpoint looks up the original decision by `content_id`, (optionally) validates the creator, flips the status from `classified` → `under_review`, records the creator's reasoning in the audit log, and returns a confirmation. **There is no automated re-classification** — every appeal goes to a human, by design.

Actual response:

```json
{
  "content_id": "dcbf10e3-7910-4c8c-af6c-b17acffb266e",
  "status": "under_review",
  "message": "Your appeal has been received and will be reviewed by a human moderator."
}
```

The matching audit-log entry afterward (note `status` and `appeal_reasoning`):

```json
{
  "content_id": "dcbf10e3-7910-4c8c-af6c-b17acffb266e",
  "creator_id": "demo-human",
  "attribution": "likely_human",
  "confidence": 0.215,
  "llm_score": 0.2,
  "stylometric_score": 0.275,
  "label_variant": "human_written",
  "status": "under_review",
  "appeal_reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical.",
  "appealed_at": "2026-06-30T12:42:22.910Z",
  "timestamp": "2026-06-30T12:42:22.900Z"
}
```

Error handling: unknown `content_id` → **404**; supplied `creator_id` that doesn't match the original submitter → **403**.

---

## Rate limiting

Implemented with Flask-Limiter (in-memory storage, keyed per client IP).

| Endpoint | Limit | Reasoning |
|---|---|---|
| `POST /submit` | **10 / minute** | A real creator submits a few pieces per session, never 10/minute. This allows normal use while blocking a script flooding the classifier with variations. |
| `POST /appeal` | **5 / hour** | Appeals require human review — no benefit to many fast appeals, and a burst from one IP signals bad faith. 5/hour is generous for legitimate use. |
| `GET /log` | **30 / minute** | Read-only, so more permissive; supports dashboards without enabling bulk scraping. |

### Verification — exact output

Twelve rapid `POST /submit` requests against a fresh server (limit 10/min):

```
request  1: 200
request  2: 200
request  3: 200
request  4: 200
request  5: 200
request  6: 200
request  7: 200
request  8: 200
request  9: 200
request 10: 200
request 11: 429
request 12: 429

200s: 10   429s: 2
```

The **exact 429 response** returned once the limit is exceeded:

```
HTTP/1.1 429 TOO MANY REQUESTS
Server: Werkzeug/3.1.8 Python/3.10.12
Content-Type: text/html; charset=utf-8
Content-Length: 118
Connection: close

<!doctype html>
<html lang=en>
<title>429 Too Many Requests</title>
<h1>Too Many Requests</h1>
<p>10 per 1 minute</p>
```

---

## Audit log

SQLite (`audit_log.db`). Every submission writes one structured row; an appeal updates that row in place. Each entry captures **timestamp, content_id, creator_id, attribution, confidence, both individual signal scores (`llm_score` + `stylometric_score`), `label_variant`, status, and appeal fields**. `GET /log` returns the most recent entries (newest first), omitting the raw `text` to keep the response compact.

Representative classified entry:

```json
{
  "content_id": "11250ad9-7af8-4b05-b11b-301bb4aa58b6",
  "creator_id": "demo-ai",
  "attribution": "likely_ai",
  "confidence": 0.8007,
  "llm_score": 0.9,
  "stylometric_score": 0.4037,
  "label_variant": "ai_generated",
  "status": "classified",
  "appeal_reasoning": null,
  "appealed_at": null,
  "timestamp": "2026-06-30T12:42:22.340Z"
}
```

(See the [Appeals](#appeals-workflow) section for an `under_review` entry with `appeal_reasoning` populated.)

---

## API reference

| Method | Path | Body | Returns |
|---|---|---|---|
| `POST` | `/submit` | `{ "text": str, "creator_id": str }` | `content_id`, `attribution`, `confidence`, `label`, `label_variant`, `low_data_warning`, `signals` |
| `POST` | `/appeal` | `{ "content_id": str, "creator_reasoning": str, "creator_id"?: str }` | `{ status: "under_review", message }` |
| `GET` | `/log` | — | `{ "entries": [...] }` |
| `GET` | `/health` | — | `{ "status": "ok" }` |

---

## Setup & run

Requires Python 3.10+ and a Groq API key in `.env` (`GROQ_API_KEY=...`).

```bash
cd ai201-project4
python -m venv .venv
./.venv/bin/pip install -r requirements.txt   # flask, flask-limiter, groq, python-dotenv

# run the server
./.venv/bin/python app.py        # serves on http://localhost:5000
```

Quick manual check:

```bash
curl -s -X POST http://localhost:5000/submit \
  -H "Content-Type: application/json" \
  -d '{"text": "The sun dipped below the horizon, painting the sky in hues of amber and rose.", "creator_id": "test-user-1"}' \
  | python -m json.tool
```

## Testing

Each layer can be tested in isolation, then end-to-end:

```bash
# 1. signals alone (no server) — prints groq + stylometric scores
./.venv/bin/python signals.py

# 2. confidence scoring / calibration on the 4 test inputs (no server)
./.venv/bin/python scoring.py

# 3. label variants (no server)
./.venv/bin/python labels.py

# with the server running (./.venv/bin/python app.py in another terminal):
./.venv/bin/python test_endpoint.py    # 4 inputs end-to-end + /log
./.venv/bin/python test_m5.py          # labels vary, appeal, complete log
./.venv/bin/python test_ratelimit.py   # 12 rapid submits -> 10x200, 2x429
```

> Note: `POST /submit` is rate-limited to 10/min, so the rate-limit test exhausts the window for ~1 minute. Restart the server (`./.venv/bin/python app.py`) for a fresh window.

---

## Known limitations

**Polished, formal human writing — especially from non-native English speakers — is the system's most likely false positive.** This is not a generic "needs more data" gap; it is a direct consequence of *both* signals failing in the *same* direction:

- **Signal 1 (LLM)** was trained to associate clean, coherent, register-consistent prose with AI. Formal academic writing, or careful writing from someone who learned English formally, is exactly that.
- **Signal 2 (stylometric)** scores uniform sentence lengths and even structure as AI-like — and formal writing is intentionally uniform.

Because both signals push the same way, the blend lands high. We observed this concretely in calibration: the `borderline_formal_human` input (a paragraph on monetary policy) scored **groq 0.80, stylometric 0.48 → confidence 0.74 → `likely_ai`** — a false positive. The system's mitigations are the *wide uncertain band*, the *non-accusatory label language*, and the *appeals path*, not suppression of the signal.

Other known gaps:

- **Short text (< 100 words).** Stylometrics is statistically meaningless on a few sentences. In practice TTR saturates to 0.0 (short texts are always lexically diverse) and punctuation density frequently saturates to 1.0, so the metric degenerates. Mitigated by the 0.8/0.2 short-text weighting and the `low_data_warning` flag — every one of our short test inputs raised it.
- **Heavily human-edited AI drafts.** A text rewritten substantially from an AI draft is undetectable by any text-only detector; the label's "does not guarantee" caveat and the appeals flow exist for exactly this grey area.
- **Non-English text.** Both signals are English-tuned (TTR norms, sentence-structure expectations); non-English content scores unreliably and is out of scope for v1.

---

## Spec reflection

**How the spec helped:** writing the *uncertainty representation* and *label* sections in `planning.md` before coding gave unambiguous targets — exact band cutoffs (0.35 / 0.65), exact weights (60/40, 80/20 short-text), and the exact label strings. Implementation became transcription rather than invention, and because the cost-asymmetry rationale ("false positives are worse") was written down first, it directly justified the deliberately wide uncertain band instead of an arbitrary 0.5 split. It also caught a bug early: I verified the AI-generated scoring function against the spec's thresholds and confirmed it matched rather than silently diverging.

**How the implementation diverged:** `planning.md`'s appeals section specifies an appeal body of `{ content_id, creator_id, reasoning }` and says the system "validates that `creator_id` matches the original submitter." The implementation instead accepts **`creator_reasoning`** (the field the grading/test flow uses) *or* `reasoning`, and makes **`creator_id` optional** — validated only when supplied. The reason: requiring a creator to re-supply their ID to appeal adds friction with little security benefit in this prototype (there's no auth layer to bind identity anyway), and the appeal is already pinned to a specific `content_id`. When `creator_id` *is* provided, the original mismatch check still runs and returns 403.

---

## AI usage

**Instance 1 — Generating Signal 2 (stylometric heuristics).** I directed the AI to generate the stylometric function from the `planning.md` Signal-2 section: four sub-metrics, each normalized to `[0,1]` with `1.0 = AI-like`, combined as a weighted average. It produced a reasonable four-function skeleton. **What I revised:** I supplied/calibrated the normalization constants myself (CV ceiling 0.6, TTR range 0.40–0.70, punctuation density 0.08) by running the functions on the project's test inputs, and I added explicit "not enough data → neutral 0.5" guards for short texts and single-paragraph inputs that the first version didn't handle. Running it standalone surfaced a real behavior — TTR saturates to 0.0 and punctuation to 1.0 on short casual text — which I documented as a limitation rather than papering over.

**Instance 2 — Generating the `POST /appeal` endpoint.** I directed the AI to generate the appeal endpoint following the `planning.md` appeals workflow (look up `content_id`, validate creator, set `under_review`, log reasoning, return confirmation). It produced an endpoint that required and strictly validated `creator_id`, matching the planning doc literally. **What I overrode:** the milestone's test flow sends `creator_reasoning` and no `creator_id`, so I changed the handler to accept both field names (`creator_reasoning` / `reasoning`) and to treat `creator_id` as optional — validated only when present (returning 403 on mismatch), 404 when the `content_id` is unknown. I verified the status actually flipped to `under_review` and the reasoning landed in the log before considering it done.

**Instance 3 — Confidence scorer review.** I asked the AI to implement the combine logic, then explicitly checked the generated function against the spec's numbers instead of trusting it. It matched (0.6/0.4, the 0.8/0.2 short-text branch, and the 0.35/0.65 bands), so I kept it — but I moved the threshold constants into `scoring.py` and had `labels.py` import them, so the label and the attribution can never disagree.
