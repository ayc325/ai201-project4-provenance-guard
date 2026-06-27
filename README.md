# Provenance Guard

Provenance Guard is an attribution API for content platforms that accept human-authored writing. It classifies submitted text as AI-generated or human-written, attaches a plain-language transparency label, logs every decision for accountability, and lets creators contest a classification through a structured appeals workflow. It is built for platform operators who want to show readers how a piece was produced.

---

## Quickstart

```bash
# create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# install dependencies
pip install -r requirements.txt

# add your Groq API key to a .env file
echo "GROQ_API_KEY=your_key_here" > .env

# run the server (port 5001 — macOS reserves 5000 for AirPlay)
python app.py
```

---

## Testing

### 1. Submit text for analysis

```bash
curl -s -X POST http://localhost:5001/submit \
  -H "Content-Type: application/json" \
  -d '{"text": "Furthermore, it is important to note that leveraging holistic approaches to stakeholder engagement is transformative for organizational paradigm shifts. In conclusion, robust solutions are essential for sustainable growth.", "creator_id": "my-creator-id"}' | python3 -m json.tool
```

Save the `content_id` from the response — you need it for the appeal step.

### 2. File an appeal

```bash
curl -s -X POST http://localhost:5001/appeal \
  -H "Content-Type: application/json" \
  -d '{"content_id": "PASTE-CONTENT-ID-HERE", "creator_id": "my-creator-id", "creator_reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical."}' | python3 -m json.tool
```

You can also use the content_id as a URL path parameter:

```bash
curl -s -X POST http://localhost:5001/appeal/PASTE-CONTENT-ID-HERE \
  -H "Content-Type: application/json" \
  -d '{"creator_id": "my-creator-id", "creator_reasoning": "I wrote this myself."}' | python3 -m json.tool
```

### 3. View the audit log

```bash
curl -s http://localhost:5001/log | python3 -m json.tool
```

### 4. Test rate limiting

Run 12 rapid requests — you should see 200 for the first 10 and 429 after:

```bash
for i in $(seq 1 12); do
  curl -s -o /dev/null -w "%{http_code}\n" -X POST http://localhost:5001/submit \
    -H "Content-Type: application/json" \
    -d '{"text": "This is a test submission for rate limit testing purposes only.", "creator_id": "ratelimit-test"}'
done
```

---

## API Reference

### POST /submit

Submit text content for attribution analysis.

Request body:

```json
{
  "text": "string (required, 1–5000 characters)",
  "creator_id": "string (required)"
}
```

Response:

```json
{
  "content_id": "string (UUID — use this for appeals)",
  "attribution_result": "ai | human",
  "confidence": 0.0,
  "label": "string (plain-language transparency label)"
}
```

Returns `400` if either field is missing or `text` exceeds 5000 characters.
Returns `429` if the per-IP or server-wide rate limit has been reached.

---

### POST /appeal/\<content_id\>

Contest a classification using the content_id as a URL path parameter.

Request body:

```json
{
  "creator_id": "string (required)",
  "creator_reasoning": "string (required, 1–2000 characters)"
}
```

### POST /appeal

Same as above but accepts `content_id` in the request body instead of the URL.

```json
{
  "content_id": "string (required)",
  "creator_id": "string (required)",
  "creator_reasoning": "string (required, 1–2000 characters)"
}
```

Response (both routes):

```json
{
  "appeal_id": "string (UUID)",
  "content_id": "string",
  "status": "under_review",
  "message": "Your appeal has been received and the content status updated to under_review."
}
```

Returns `404` if `content_id` does not exist. Returns `409` if an appeal is already under review for that content.

---

### GET /log

Return the full audit log as a JSON array of audit entries (see Audit Log section below).

---

## Architecture Overview

A piece of text enters the system through `POST /submit`. The first layer it hits is the **rate limiter**, which checks the submitting IP against a sliding window counter — if the sender has exceeded the allowed requests per minute, the request is rejected before any AI compute is spent. This is the cheapest check and runs first.

If the rate check passes, the text moves to the **multi-signal detection pipeline**, which runs two independent analyses whose outputs are fused:

1. **Signal A — LLM Classifier**: the raw text is sent to the Groq API with a structured system prompt. The model returns `{ "result": "ai"|"human", "confidence": "high"|"medium"|"low" }`. This signal reads semantic meaning, tone, and contextual coherence.

2. **Signal B — Stylometric Heuristics**: three statistical properties are computed in pure Python — sentence length variance, linguistic keyword markers, and punctuation density — and averaged into a single `stylometric_score` (0.0–1.0, where 1.0 = most AI-like).

Both signals are handed to the **confidence scorer**, which converts the LLM's categorical confidence string to a numeric value and applies a weighted average (0.80 LLM + 0.20 stylometric) to produce a `combined_score`. Attribution is "ai" if `combined_score > 0.5`, "human" otherwise. Displayed confidence is `abs(combined_score - 0.5) * 2` — how far the score is from maximum ambiguity.

The **label generator** maps `(attribution_result, confidence)` to one of three plain-language label variants using a 0.60 threshold.

Finally, two writes happen in parallel: the **audit logger** records the full decision payload, and the **ContentRecord** is stored in memory with a unique `content_id`. The endpoint returns `{ content_id, attribution_result, confidence, label }` to the caller.

```text
SUBMISSION FLOW
═══════════════

Client
  │
  │  POST /submit { text, creator_id }
  ▼
┌─────────────────────┐
│    Rate Limiter     │──── over limit ──────────────► 429 Too Many Requests
│  (per-IP, 10/min)  │
└──────────┬──────────┘
           │ passes
           ▼
┌─────────────────────┐
│   Input Validator   │──── invalid ─────────────────► 400 Bad Request
│  (length, fields)   │
└──────────┬──────────┘
           │ validated text
     ┌─────┴───────────────────────────┐
     │                                 │
     ▼                                 ▼
┌──────────────────┐       ┌───────────────────────────┐
│  Signal A:       │       │  Signal B:                │
│  LLM Classifier  │       │  Stylometric Heuristics   │
│                  │       │                           │
│  → result        │       │  → sentence_len_variance  │
│  → confidence    │       │  → keyword_markers        │
│  → llm_score     │       │  → punctuation_density    │
│    (0.0–1.0)     │       │  → stylometric_score      │
└────────┬─────────┘       └──────────────┬────────────┘
         │ llm_score                       │ stylometric_score
         └──────────────┬──────────────────┘
                        ▼
           ┌────────────────────────┐
           │    Confidence Scorer   │
           │                        │
           │  combined =            │
           │    0.80×llm            │
           │  + 0.20×stylometric    │
           │                        │
           │  result = "ai" if      │
           │    combined > 0.5      │
           │                        │
           │  confidence =          │
           │    |combined−0.5| × 2  │
           └────────────┬───────────┘
                        ▼
              ┌──────────────────┐
              │  Label Generator │
              │                  │
              │  confidence≥0.60 │
              │   → high-conf    │
              │  confidence<0.60 │
              │   → uncertain    │
              └────────┬─────────┘
                       │ label_text
            ┌──────────┴───────────┐
            ▼                      ▼
   ┌─────────────────┐   ┌──────────────────────┐
   │   Audit Logger  │   │  ContentRecord Store  │
   │  (event_type:   │   │  content_id (UUID)    │
   │  attribution_   │   │  status: "analyzed"   │
   │  decision)      │   │  result, confidence   │
   └─────────────────┘   └──────────────────────┘
            │
            ▼
   Response: { content_id, attribution_result,
               confidence, label }


APPEAL FLOW
═══════════

Client
  │
  │  POST /appeal/{content_id} { creator_id, creator_reasoning }
  ▼
┌──────────────────────────┐
│  Validate content_id     │──── not found ──────────► 404 Not Found
│  exists in ContentRecord │──── already appealed ───► 409 Conflict
└────────────┬─────────────┘
             │ record found
             ▼
┌──────────────────────────────────────┐
│  Update ContentRecord                │
│  status: "analyzed" → "under_review" │
└──────────────┬───────────────────────┘
               │
     ┌─────────┴──────────┐
     ▼                    ▼
┌──────────────────┐  ┌───────────────────────┐
│   Audit Logger   │  │   Appeal Record Store │
│  (event_type:    │  │  appeal_id (UUID)     │
│  appeal_filed)   │  │  content_id           │
└──────────────────┘  │  creator_id           │
                      │  reasoning            │
                      └───────────────────────┘
             │
             ▼
   Response: { appeal_id, content_id,
               status: "under_review" }
```

---

## Detection Pipeline

### Signal A — LLM Classifier

Sends the text to the Groq API (`llama-3.3-70b-versatile`) with a structured system prompt. The model returns `{ "result": "ai"|"human", "confidence": "high"|"medium"|"low" }`. JSON mode is enabled to force valid structure; parse failures fall back to `{ "result": "uncertain", "confidence": "low" }` so the stylometric signal still drives the combined score rather than crashing.

**What it captures:** Semantic meaning, tone, contextual coherence, and naturalness of expression. AI writing trained on RLHF produces a characteristic "helpful and coherent" register — confident structure, predictable hedges, smooth transitions. Human creative writing shows idiosyncratic voice, unexpected tonal shifts, and deliberate rule-breaking.

**Known blind spot:** Nondeterministic across calls; can be steered by framing. Does not capture structural properties of the text.

**Model choice:** The 8B model (`llama-3.1-8b-instant`) was tested first and classified everything as "human/high" regardless of content — the 70B model is required for reliable discrimination.

---

### Signal B — Stylometric Heuristics

Three (or four) statistical features computed in pure Python, no ML required:

1. **Sentence length variance** — standard deviation of word counts across sentences. AI writing optimizes for readability and tends toward uniform lengths; human writing is messier and more variable. Low std dev → score near 1.0 (AI-like).

2. **Linguistic keyword markers** — counts AI-characteristic phrases ("furthermore", "it is important to note", "stakeholders", "leverage", "delve into") and casual human phrases ("lmao", "tbh", "honestly?", "ok so"). Net score of +4 AI phrases → 1.0; net of −4 human phrases → 0.0. This replaced the original type-token ratio as the primary short-text feature after calibration showed TTR inflates to near-1.0 for all texts under 80 words.

3. **Punctuation density** — punctuation characters ÷ total characters. Human writing (especially poetry and personal essays) uses punctuation expressively; AI output tends toward grammatically correct but expressively flat punctuation.

4. **Type-token ratio (texts ≥ 80 words only)** — unique words ÷ total words. AI text reuses common collocations; human writing tends toward greater lexical diversity. Disabled for short texts due to length inflation.

Each feature is normalized to 0.0–1.0 (where 1.0 = most AI-like) and averaged into a single `stylometric_score`.

**Known blind spot:** Cannot read meaning at all. Formal or conservative human writing (academic prose, L2 English, strict poetic forms) scores AI-like on all three structural features. This is an equity-relevant limitation — see Known Limitations.

---

### Fusion strategy

Weighted average: **0.80 LLM + 0.20 stylometric.**

The LLM categorical confidence string is converted to a numeric score: `"ai/high" → 0.90`, `"ai/medium" → 0.65`, `"ai/low" → 0.45`, `"human/high" → 0.10`, `"human/medium" → 0.35`, `"human/low" → 0.55`. The weights were calibrated during M4 testing — the original 0.60/0.40 split allowed the stylometric signal's clustering (0.65–0.72 for all short texts) to compress confidence scores below the reachable threshold. The higher LLM weight lets the model's strong discrimination dominate.

---

## Confidence Scoring

The `combined_score` (internal) is a probability estimate that the content is AI-generated, on 0.0–1.0 where 1.0 = definitely AI. The returned `confidence` field represents *certainty about the attribution result*:

```python
confidence = abs(combined_score - 0.5) * 2
```

This maps maximum ambiguity (combined = 0.5) to confidence = 0.0, and maximum certainty (combined = 0.0 or 1.0) to confidence = 1.0.

A `confidence` of 0.51 is structurally different from 0.95: the 0.51 case means both signals pointed the same direction but weakly; the 0.95 case means both agreed strongly. The label system responds differently to these two cases.

**Uncertainty enters from two sources:**

1. **Signal disagreement** — when the LLM says human and stylometrics say AI, the weighted average lands closer to 0.5, producing a low confidence score.
2. **Low LLM confidence** — when the LLM returns "medium" or "low", the numeric score is pulled toward 0.5, propagating the model's own uncertainty into the final score.

**Example — high-confidence AI result:**

Input: *"Furthermore, it is important to note that leveraging holistic approaches to stakeholder engagement is transformative for organizational paradigm shifts. In conclusion, robust solutions are essential for sustainable growth."*

```json
{
  "attribution_result": "ai",
  "confidence": 0.7914,
  "combined_score": 0.8957,
  "llm_score": 0.9,
  "stylometric_score": 0.8787
}
```

The LLM returned `ai/high` (score 0.90). The stylometric signal found multiple AI keyword markers ("furthermore", "it is important to note", "leveraging", "stakeholders", "transformative") and low sentence length variance, producing a score of 0.88. Both signals agreed strongly → combined score near 1.0 → confidence 0.79 → high-confidence AI label.

**Example — uncertain result (ambiguous literary prose):**

Input: *"The morning light fell across the wooden floor in long diagonals. She sat with her coffee, watching dust motes drift through the air. Outside, a truck rattled past on the cobblestones. She thought about calling her mother. She decided not to."*

```json
{
  "attribution_result": "human",
  "confidence": 0.5588,
  "combined_score": 0.2206,
  "llm_score": 0.1,
  "stylometric_score": 0.7031
}
```

The LLM read the specific concrete details and sparse minimalist voice as clearly human (`human/high`, score 0.10). The stylometric signal, however, scored it AI-like (0.70) — short uniform sentences with low variance, no expressive punctuation, no casual human keyword markers. The two signals disagreed sharply; the weighted average landed at 0.22, confidence 0.56, just below the 0.60 threshold → uncertain label. This is the system working as intended: genuine disagreement produces genuine uncertainty rather than a confident wrong answer.

**How scores were validated:** Three deliberate test inputs were used:

- Synthetic AI text with hedging phrases → `confidence` consistently above 0.60, attributed "ai"
- Casual human text with fragments, typos, expressive punctuation → `confidence` above 0.60, attributed "human"
- Ambiguous literary prose (short declarative sentences, no keyword markers either direction) → `confidence` below 0.60 → uncertain label

---

## Transparency Labels

Three label variants are possible. The variant shown depends on the confidence score and attribution result.

### High-confidence AI

> Trigger condition: `attribution_result == "ai"` and `confidence >= 0.60`
>
> Display text: "Our analysis found strong indicators that this content was generated with AI assistance. Confidence: [X]%."

### High-confidence Human

> Trigger condition: `attribution_result == "human"` and `confidence >= 0.60`
>
> Display text: "Our analysis found strong indicators that this content was written by a human author. Confidence: [X]%."

### Uncertain

> Trigger condition: `confidence < 0.60`
>
> Display text: "Our analysis was inconclusive. This content shows mixed or weak signals — our tools were not confident enough to make a determination. The creator may wish to submit an appeal if this result is unexpected."

**Threshold calibration:** The original spec used 0.70. After M4 testing, clearly human text reached a maximum confidence of ~0.63 and clearly AI text reached ~0.79. A threshold of 0.70 would prevent clearly human text from ever triggering the high-confidence human label. The threshold was lowered to 0.60 to make all three variants reachable with the current signal set.

**Language choices:** The high-confidence labels say "found strong indicators" rather than "determined" or "detected" to reflect the probabilistic nature of the system. The uncertain label does not imply anything about the creator — it surfaces the system's own limitation.

---

## Rate Limiting

Flask-Limiter is applied to the `/submit` endpoint with in-memory storage (suitable for a single-process development server; a production deployment would use Redis).

| Dimension | Value | Reasoning |
| --- | --- | --- |
| Window | 60 seconds | Easy to reason about; permissive of short bursts, which is appropriate for a submission API |
| Per-IP limit | 10 requests / minute | A creator submitting their own work is unlikely to need more than a few per minute; allows burst testing without enabling systematic scraping |
| Daily limit | 100 requests / day | Caps total usage on a sustained basis without blocking legitimate users |
| Scope | Per-IP (remote address) | Targets individual bad actors; a separate server-wide limit would be added for coordinated floods in production |

Requests over the limit receive `429 Too Many Requests`.

**Rate limit test output** (12 rapid requests — 10 succeed, then 429):

```text
200
200
200
200
200
200
200
429
429
429
429
429
```

Note: the first 7 show 200 here because 3 prior requests in the same session had already consumed 3 of the 10 slots. The 10th total request from the IP was the last 200, and the 11th onward received 429 — confirming the per-IP limit is working correctly.

---

## Audit Log

Every attribution decision and appeal is captured as a structured entry. At least 3 entries are visible in a running session via `GET /log`.

### Entry schema

| Field | Type | Description |
| --- | --- | --- |
| `id` | string | Unique entry identifier (UUID) |
| `content_id` | string | The content this entry belongs to |
| `event_type` | string | `attribution_decision` or `appeal_filed` |
| `payload` | object | Event-specific data (result, confidence, signals, reasoning) |
| `timestamp` | string | ISO 8601 |

`attribution_decision` payload fields: `creator_id`, `attribution_result`, `confidence`, `combined_score`, `llm_score`, `llm_result`, `llm_confidence`, `stylometric_score`, `stylometric_detail` (sub-scores), `label_text`

`appeal_filed` payload fields: `appeal_id`, `creator_id`, `reasoning`, `original_attribution_result`, `original_confidence`

### Sample log output

Four entries shown: all three label variants and one appeal. (The full log also contains rate-limit test entries from the 12-request burst test.)

```json
[
  {
    "id": "f699bc46-3a3e-4e2e-8edc-36aba3bcc1dd",
    "content_id": "4625e464-a224-4afa-9fce-feb4ab2641ab",
    "event_type": "attribution_decision",
    "payload": {
      "attribution_result": "ai",
      "combined_score": 0.8957,
      "confidence": 0.7914,
      "creator_id": "test-ai-user",
      "label_text": "Our analysis found strong indicators that this content was generated with AI assistance. Confidence: 79%.",
      "llm_confidence": "high",
      "llm_result": "ai",
      "llm_score": 0.9,
      "stylometric_detail": {
        "keyword": 1.0,
        "punctuation_density": 0.8312,
        "sentence_len_variance": 0.8047,
        "type_token_ratio": null
      },
      "stylometric_score": 0.8787
    },
    "timestamp": "2026-06-27T04:25:40.745975+00:00"
  },
  {
    "id": "122e212a-ab10-4749-a460-166de2760c6e",
    "content_id": "11f8a8a3-6183-4fe2-abf6-396ff3c79fb8",
    "event_type": "attribution_decision",
    "payload": {
      "attribution_result": "human",
      "combined_score": 0.1856,
      "confidence": 0.6288,
      "creator_id": "test-human-user",
      "label_text": "Our analysis found strong indicators that this content was written by a human author. Confidence: 63%.",
      "llm_confidence": "high",
      "llm_result": "human",
      "llm_score": 0.1,
      "stylometric_detail": {
        "keyword": 0.0,
        "punctuation_density": 0.8847,
        "sentence_len_variance": 0.699,
        "type_token_ratio": null
      },
      "stylometric_score": 0.5279
    },
    "timestamp": "2026-06-27T04:25:40.925915+00:00"
  },
  {
    "id": "c3e2cfd5-98b0-48c4-81b0-26dd75b1728b",
    "content_id": "fc8fd3f8-cdc5-425c-a1be-4bba2943a5a5",
    "event_type": "attribution_decision",
    "payload": {
      "attribution_result": "human",
      "combined_score": 0.2206,
      "confidence": 0.5588,
      "creator_id": "test-formal-user",
      "label_text": "Our analysis was inconclusive. This content shows mixed or weak signals — our tools were not confident enough to make a determination. The creator may wish to submit an appeal if this result is unexpected.",
      "llm_confidence": "high",
      "llm_result": "human",
      "llm_score": 0.1,
      "stylometric_detail": {
        "keyword": 0.5,
        "punctuation_density": 0.759,
        "sentence_len_variance": 0.8503,
        "type_token_ratio": null
      },
      "stylometric_score": 0.7031
    },
    "timestamp": "2026-06-27T04:26:06.444975+00:00"
  },
  {
    "id": "de63ae01-4170-4da9-917b-cbdd8cc0bb1f",
    "content_id": "4625e464-a224-4afa-9fce-feb4ab2641ab",
    "event_type": "appeal_filed",
    "payload": {
      "appeal_id": "07db6bcd-d7dd-41c8-8d39-fe4ac017e9c5",
      "creator_id": "test-ai-user",
      "original_attribution_result": "ai",
      "original_confidence": 0.7914,
      "reasoning": "I wrote this myself from personal experience. I am a non-native English speaker and my writing style may appear more formal than typical."
    },
    "timestamp": "2026-06-27T04:26:06.466924+00:00"
  }
]
```

---

## Design Decisions & Trade-offs

**Why two separate signals instead of one?** The LLM and stylometric signals are deliberately independent — they measure different things (semantic vs. structural). When they disagree, that disagreement is genuine information that produces a lower confidence score and triggers the uncertain label rather than silently picking a side.

**Why weight LLM at 0.80 instead of 0.60?** Initial calibration (0.60/0.40) allowed the stylometric signal's tendency to cluster in the 0.65–0.72 range for short texts to compress all confidence scores below the reachable threshold. Raising the LLM weight lets the model's strong semantic discrimination dominate while still incorporating the structural signal.

**Why not majority vote between signals?** With only two signals, majority vote degenerates to "whichever disagrees wins." A weighted average preserves the degree of disagreement in the final confidence score.

**Why is there no automated re-classification on appeal?** An appeal is a human recourse mechanism, not a re-run trigger. Automated re-classification would produce the same result (the signal inputs haven't changed) and would give creators a false sense that their appeal was reviewed.

**Why in-memory storage?** This is a single-process development server. The audit log requirement is that `GET /log` returns at least 3 entries in a running session, not that decisions persist across restarts. A production deployment would use a database or append-only JSONL file.

**What I'd change for a real deployment:**

- *Signal A model:* The Groq-hosted Llama model is free-tier and nondeterministic. For production I'd evaluate fine-tuned classifiers trained specifically on AI-vs-human text (e.g. the OpenAI detector dataset), or at minimum pin a specific model version and run the same text twice and average, to reduce call-to-call variance.
- *Signal B calibration:* The keyword list is hand-curated and will drift as AI writing styles evolve. A production system would derive these phrase weights from a labeled training corpus and re-evaluate them periodically.
- *Storage:* Replace the in-memory dict with a database (Postgres or SQLite at minimum) so records survive restarts, can be queried, and support the appeal review workflow that is currently out of scope.
- *Rate limiting:* Move from in-memory to Redis so limits persist across server restarts and work correctly if multiple processes run behind a load balancer.
- *Appeals:* Add a human review queue and status transitions beyond "under_review" — the current system captures the appeal but has no path to resolution.

---

## Known Limitations

**L2 English writers** — Simple vocabulary, short conservative sentences, and minimal expressive punctuation all score AI-like on the stylometric signal. A non-native English speaker writing in English is structurally indistinguishable from AI output on features 1 and 3. This is an equity-relevant failure mode: the features that correlate with AI output also correlate with writing in a second language. An appeal is the only recourse, but a misclassified writer may not know they can appeal or why they were flagged.

**Formal literary writing** — Strict poetic forms (sonnets, villanelles) enforce uniform line lengths and precise diction. Both signals tend to lean AI for metrically regular work, but the low combined confidence should trigger the uncertain label rather than a confident false positive.

**Deliberate stylistic mimicry** — AI text prompted to include typos, fragments, and expressive punctuation will score human-like. Neither signal can catch deliberate stylistic deception.

**Nondeterminism** — The LLM signal is nondeterministic; the same text may receive marginally different confidence levels across calls. This is inherent to the model, not a bug.

**No authentication** — The `creator_id` field is a free-form string with no authentication layer. Anyone who knows a `content_id` can file an appeal against it. This is explicitly out of scope for this project.

---

## Spec Reflection

**One way the spec helped:** The seam analysis in planning.md — the table listing every boundary where data crosses between components and what breaks if the types are misaligned — was directly useful during implementation. Specifically, the note that the LLM might return an unexpected confidence string (e.g., "very high") and cause a `KeyError` led me to add a `.get(..., 0.5)` fallback in the score map from the start, rather than discovering it later through a runtime crash. Writing out failure modes before writing code made the error handling deliberate rather than reactive.

**One way the implementation diverged from the spec:** The original spec specified a 0.60/0.40 LLM/stylometric weight split and a 0.70 confidence threshold for high-confidence labels. Both had to be revised after calibration testing. The stylometric signal clustered in the 0.65–0.72 range for all short texts regardless of content, which compressed confidence scores below the threshold — clearly AI text was only reaching ~0.40 confidence with the original weights. The weights were adjusted to 0.80/0.20 and the threshold lowered to 0.60. The spec was right about the architecture; it was wrong about the specific numbers, which could only be discovered empirically. This is a reminder that thresholds and weights in ML-adjacent systems are hypotheses, not decisions — they need to be validated against real inputs before they're treated as correct.

---

## AI Usage

### Instance 1 — Signal B (stylometric heuristics) function

I provided the AI tool with the Signal B spec from planning.md: the three features to compute (sentence length variance, type-token ratio, punctuation density), the normalization approach (0.0–1.0 per feature, averaged), and the data contract (`compute_stylometric_score(text: str) -> dict`). The AI generated a working implementation. I then tested it against three inputs in the Python REPL and found that the type-token ratio feature was inflating to near-1.0 for all texts under 80 words, making it non-discriminative for short poems and excerpts. I overrode this by adding the 80-word gate and replacing TTR as the primary short-text feature with the linguistic keyword marker approach, which was more discriminative across the actual input lengths I was testing.

### Instance 2 — Confidence scorer and LLM integration

I gave the AI the weighted average formula (`0.6 × llm + 0.4 × stylometric`), the categorical-to-numeric conversion table, and the confidence derivation formula (`abs(combined - 0.5) * 2`). The AI generated `classify_with_llm()` and `compute_confidence()`. After wiring both into the submission endpoint and testing with real inputs, I found the original 0.60/0.40 weights caused clearly AI text to reach only ~0.40 confidence — not enough to trigger the high-confidence label. I revised the weights to 0.80/0.20 and updated the conversion table values to better reflect the LLM's discrimination, which resolved the calibration issue. The AI produced structurally correct code; the weights required empirical tuning that couldn't be done before seeing real outputs.

## Demo Video

- [Video](https://youtu.be/kQnPslLzFwI)