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

```json
[
  {
    "id": "a1b2c3d4-...",
    "content_id": "4625e464-...",
    "event_type": "attribution_decision",
    "payload": {
      "attribution_result": "ai",
      "confidence": 0.7914,
      "combined_score": 0.8957,
      "llm_score": 0.9,
      "llm_result": "ai",
      "llm_confidence": "high",
      "stylometric_score": 0.8787,
      "stylometric_detail": {
        "sentence_len_variance": 0.8,
        "keyword": 1.0,
        "punctuation_density": 0.7,
        "type_token_ratio": null
      },
      "label_text": "Our analysis found strong indicators that this content was generated with AI assistance. Confidence: 79%."
    },
    "timestamp": "2026-06-27T04:25:40.745975+00:00"
  },
  {
    "id": "e5f6g7h8-...",
    "content_id": "4625e464-...",
    "event_type": "appeal_filed",
    "payload": {
      "appeal_id": "07db6bcd-...",
      "creator_id": "test-ai-user",
      "reasoning": "I wrote this myself from personal experience.",
      "original_attribution_result": "ai",
      "original_confidence": 0.7914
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

---

## Known Limitations

**L2 English writers** — Simple vocabulary, short conservative sentences, and minimal expressive punctuation all score AI-like on the stylometric signal. A non-native English speaker writing in English is structurally indistinguishable from AI output on features 1 and 3. This is an equity-relevant failure mode: the features that correlate with AI output also correlate with writing in a second language. An appeal is the only recourse, but a misclassified writer may not know they can appeal or why they were flagged.

**Formal literary writing** — Strict poetic forms (sonnets, villanelles) enforce uniform line lengths and precise diction. Both signals tend to lean AI for metrically regular work, but the low combined confidence should trigger the uncertain label rather than a confident false positive.

**Deliberate stylistic mimicry** — AI text prompted to include typos, fragments, and expressive punctuation will score human-like. Neither signal can catch deliberate stylistic deception.

**Nondeterminism** — The LLM signal is nondeterministic; the same text may receive marginally different confidence levels across calls. This is inherent to the model, not a bug.

**No authentication** — The `creator_id` field is a free-form string with no authentication layer. Anyone who knows a `content_id` can file an appeal against it. This is explicitly out of scope for this project.
