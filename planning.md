# Provenance Guard — Planning Document

## System Overview

Provenance Guard is a backend API that classifies submitted text content as human-written or AI-generated, scores confidence in that classification, surfaces a plain-language transparency label to users, and handles appeals from creators who believe they have been misclassified. The system is designed for creative writing platforms — poems, short stories, blog posts — where false positives (flagging a human's work as AI) carry real reputational harm.

---

## Detection Signals

### Signal 1: LLM Semantic Classification (Groq)

**What it measures:** Whether the text reads as human or AI-generated at the semantic and stylistic level — coherence, naturalness of expression, register consistency, and how the ideas flow. A large language model is well-positioned to assess this because it was trained on both human and AI text and can detect subtle patterns that rule-based systems miss.

**Output format:** A score between 0.0 and 1.0, where 1.0 = high confidence AI and 0.0 = high confidence human. Extracted from the model's response via a structured prompt that asks it to return a JSON object: `{"ai_probability": 0.82, "reasoning": "..."}`

**Blind spot:** A highly polished human writer produces clean, coherent, well-structured prose — exactly what the LLM might flag as AI. Conversely, a poorly-prompted AI might produce rambling, inconsistent text that reads as human. This signal is weakest at the extremes of human craft and AI failure.

---

### Signal 2: Stylometric Heuristics (Pure Python)

**What it measures:** Statistical structural properties of the text that differ systematically between human and AI writing:

- **Sentence length variance:** AI text tends toward uniform sentence lengths. Human writing is more uneven — some very short, some very long.
- **Type-token ratio (TTR):** Vocabulary diversity. AI text reuses words more uniformly; humans have idiosyncratic word choices.
- **Punctuation density:** Humans use dashes, ellipses, and unusual punctuation more than AI models by default.
- **Paragraph length variance:** Similar to sentence length — AI outputs tend to be more evenly structured.

**Output format:** A score between 0.0 and 1.0, where 1.0 = highly uniform (AI-like) and 0.0 = highly variable (human-like). Computed as a weighted average of the four sub-metrics, each normalized to 0–1.

**Blind spot:** Poetry and highly structured prose (sonnets, formal essays) are intentionally uniform by design. A human-written sonnet will score high on the AI side of stylometrics. Very short texts (under 100 words) don't have enough data for reliable statistical variance — scores on short texts should be treated with low confidence regardless of value.

---

### Combining Signals into a Confidence Score

Both signals produce a score from 0.0 (human) to 1.0 (AI). They are combined using a **weighted average**:

```
confidence = (0.6 × groq_score) + (0.4 × stylometric_score)
```

**Rationale for weights:** The LLM signal captures semantic coherence — a richer and more holistic assessment. Stylometrics is a useful corroborating signal but has more false positives on structured human writing, so it receives lower weight. The 60/40 split reflects this asymmetry.

**Short text adjustment:** If the input text is under 100 words, the stylometric score is down-weighted further:
```
confidence = (0.8 × groq_score) + (0.2 × stylometric_score)
```
Because stylometrics is unreliable on short texts, the LLM signal dominates.

---

## Uncertainty Representation

### What confidence scores mean

| Score range | Interpretation | Label shown |
|---|---|---|
| 0.00 – 0.35 | High confidence human | Human-written label |
| 0.36 – 0.64 | Uncertain — signals disagree or are weak | Uncertain label |
| 0.65 – 1.00 | High confidence AI | AI-generated label |

**Why these thresholds?** The uncertain band is intentionally wide (nearly 30 points) because false positives are worse than false negatives on a creative platform. The system only commits to "high confidence AI" when both signals are pointing strongly in the same direction. A score of 0.60 — even though it leans AI — produces an uncertain label, not an AI label. This reflects the real cost asymmetry: a wrongly flagged human writer loses trust and reputation; a missed AI post is a missed catch.

**What 0.5 means:** Genuine uncertainty — the signals are contradictory or the text is ambiguous. Not "slightly AI" — actually unknown.

**What 0.85 means:** Strong agreement between both signals that the text is AI-generated. This is when the system is willing to show a high-confidence AI label.

---

## Transparency Label Design

Three label variants. These are the exact strings the system returns and the platform would display.

### High-confidence AI (confidence ≥ 0.65)

```
⚠️ AI-Generated Content Detected
Our system found patterns strongly associated with AI-generated writing in this submission
(confidence: {score}%). This content has been flagged for review.
If you wrote this yourself, you can contest this decision — your appeal will be reviewed by a human.
```

### Uncertain (confidence 0.36–0.64)

```
🔍 Attribution Unclear
Our system could not confidently determine whether this content was written by a human or generated by AI
(confidence: {score}%). No action has been taken.
If you believe this assessment is inaccurate, you can submit an appeal with additional context.
```

### High-confidence Human (confidence ≤ 0.35)

```
✅ Appears Human-Written
Our system found no strong indicators of AI-generated content in this submission
(confidence: {score}% human). This label does not guarantee human authorship.
```

**Design notes:**
- All three labels include the confidence score so readers understand it is probabilistic, not certain.
- The AI label explicitly names the appeal path. Creators should never feel stuck.
- The human label includes a caveat ("does not guarantee") — the system can be wrong in both directions.
- Language is plain and non-accusatory. "Found patterns associated with" not "you used AI."

---

## Appeals Workflow

### Who can appeal
Any creator whose content has been classified. Appeals are identified by `content_id` (returned at submission time) and `creator_id`.

### What they provide
```json
{
  "content_id": "abc123",
  "creator_id": "user_456",
  "reasoning": "I wrote this poem over three weeks. Here is context about my process..."
}
```

### What the system does when an appeal is received
1. Looks up the original decision in the audit log by `content_id`
2. Validates that `creator_id` matches the original submitter
3. Updates the content status from `classified` to `under_review`
4. Appends an appeal record to the audit log with timestamp, creator reasoning, and original decision
5. Returns a confirmation to the creator: `{ "status": "under_review", "message": "Your appeal has been received and will be reviewed by a human moderator." }`

### What a human reviewer sees
When a moderator opens the appeal queue (`GET /appeals`), they see:
- Original submission text
- Original classification result and confidence score
- Both individual signal scores (Groq + stylometric)
- Creator's appeal reasoning
- Timestamp of original decision and appeal

### What the system does NOT do
Automated re-classification on appeal is not implemented. Every appeal goes to a human reviewer. This is intentional — the system is uncertain enough that automated re-review would not add meaningful signal.

---

## Anticipated Edge Cases

### Edge Case 1: Polished human poetry flagged as AI
A human-written sonnet — intentionally structured, uniform sentence lengths, formal vocabulary — will score high on stylometrics (uniform = AI-like) and may score moderate on the Groq signal (clean and coherent = AI-like). A skilled poet is most at risk of false positive.

**Mitigation:** The uncertain band is wide. A score of 0.60 on a poem gets an uncertain label, not an AI label. The poet can appeal with context about their process. The system's label language is non-accusatory — "patterns associated with" not "this is AI."

### Edge Case 2: Short text (under 100 words)
A haiku or flash fiction piece doesn't have enough text for stylometric variance to be meaningful. Sentence length variance from 3 sentences is noise, not signal.

**Mitigation:** Short text detection — if under 100 words, the stylometric weight drops to 0.2 and Groq carries 0.8. The API response also includes a `low_data_warning: true` flag when this applies, so the platform can communicate additional uncertainty to the user.

### Edge Case 3: AI text that was heavily edited by a human
A creator starts with an AI draft but rewrites it substantially. The final text may be mostly human in voice but retain some AI structural patterns.

**Mitigation:** The system cannot detect this — it is a fundamental limitation of any text-only detector. The label acknowledges this: "This label does not guarantee human authorship" and "our system found patterns associated with." The appeals workflow exists precisely for these grey areas.

### Edge Case 4: Non-English text
Both the Groq LLM signal and the stylometric heuristics were developed with English text in mind. Vocabulary diversity (TTR) and sentence structure norms differ by language. Non-English content may score unreliably.

**Mitigation:** Not handled in v1. The system should include a `language: "en"` field in the response and flag non-English content with a `low_confidence_override: true` if detected, forcing an uncertain label regardless of raw score.

---

## Architecture

### Diagram

```
SUBMISSION FLOW
===============

Creator
  |
  | POST /submit { text, creator_id }
  ↓
Flask Route Handler
  |
  |── validates input (length, required fields)
  ↓
Signal 1: Groq LLM
  |  sends text to llama-3.3-70b-versatile
  |  returns groq_score (0.0–1.0)
  ↓
Signal 2: Stylometric Heuristics
  |  computes sentence variance, TTR,
  |  punctuation density, paragraph variance
  |  returns stylometric_score (0.0–1.0)
  ↓
Confidence Scorer
  |  weighted average → confidence (0.0–1.0)
  |  applies short-text adjustment if needed
  ↓
Label Generator
  |  maps confidence → label variant
  |  fills in score into label text
  ↓
Audit Logger
  |  writes to SQLite: content_id, creator_id,
  |  text, groq_score, stylometric_score,
  |  confidence, label, timestamp, status
  ↓
API Response
  { content_id, result, confidence, label, signals }


APPEAL FLOW
===========

Creator
  |
  | POST /appeal { content_id, creator_id, reasoning }
  ↓
Flask Route Handler
  |
  |── looks up content_id in audit log
  |── validates creator_id matches
  ↓
Status Updater
  |  sets status = "under_review"
  ↓
Audit Logger
  |  appends appeal record with reasoning + timestamp
  ↓
API Response
  { status: "under_review", message }
```

### Narrative

The submission flow routes text through two independent detection signals — a semantic LLM assessment and a structural stylometric analysis — before combining them into a single confidence score that drives both the label selection and the audit log entry. Every component writes to the audit log before the response is returned, ensuring no decision goes unrecorded even if the client drops the connection.

The appeal flow is intentionally thin: it captures the creator's reasoning, updates the content status, and hands off to a human reviewer rather than attempting automated re-classification. This reflects the core design principle that the system should acknowledge uncertainty and give humans a path to resolution, not paper over uncertainty with automation.

---

## Rate Limiting

### Chosen limits
- `POST /submit`: **10 requests per minute per IP**
- `POST /appeal`: **5 requests per hour per IP**
- `GET /log`: **30 requests per minute per IP**

### Reasoning
**Submit (10/min):** A real creator submitting original work might submit a few pieces in a session, but not 10 in a minute. 10/min allows normal use while blocking automated flooding. An adversary trying to probe the classifier with variations would hit this limit within seconds.

**Appeal (5/hour):** Appeals require human review — there is no benefit to submitting many appeals quickly, and a high rate of appeals from one IP is a signal of bad faith. 5/hour is generous for legitimate use (you might appeal 2–3 pieces in a session) while limiting abuse.

**Log (30/min):** Read-only, so more permissive. 30/min supports monitoring tools and dashboards without enabling scraping of the full audit history.

---

## AI Tool Plan

### Milestone 3: Submission endpoint + Signal 1 (Groq)

**Spec sections to provide:** Detection Signals (Signal 1 only), Architecture diagram (submission flow), Transparency Label design (so the scaffold knows what shape the response takes).

**What to ask for:** Flask app skeleton with `POST /submit` route, input validation, and the Groq signal function that returns a `groq_score` between 0–1. Ask for the function to be isolated and testable independently of the route.

**How to verify:** Call the Groq function directly with 3 inputs — a clearly human text (a casual blog post with typos), a clearly AI text (clean structured essay), and an ambiguous one (polished poem). Check that the scores are meaningfully different, not all clustering around 0.5.

---

### Milestone 4: Signal 2 + Confidence Scoring

**Spec sections to provide:** Detection Signals (Signal 2 + combining section), Uncertainty Representation (thresholds and weights), Architecture diagram.

**What to ask for:** Stylometric heuristics function computing the four sub-metrics and returning a combined `stylometric_score`, plus the confidence scorer that applies the weighted average and short-text adjustment.

**How to verify:** Run both signals on the same three test inputs from M3. Check that the confidence scores vary meaningfully — the clearly AI text should score above 0.65, the clearly human text below 0.35, and the ambiguous text in the 0.36–0.64 range. If the scores all cluster, the weights or normalization need adjustment.

---

### Milestone 5: Production layer (labels, appeals, rate limiting, audit log)

**Spec sections to provide:** Transparency Label Design (all three variants with exact text), Appeals Workflow, Rate Limiting, Architecture diagram (both flows).

**What to ask for:** Label generation function that takes a confidence score and returns the correct label text with score filled in; `POST /appeal` endpoint; Flask-Limiter configuration for all three endpoints; SQLite audit log schema and write function.

**How to verify:**
- Hit the submit endpoint with scores in each of the three bands and confirm the correct label variant is returned each time.
- Submit an appeal and confirm the audit log entry updates to `under_review`.
- Exceed the rate limit and confirm a 429 response is returned.
- Call `GET /log` and confirm at least 3 entries are visible with all required fields.