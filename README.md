# Provenance Guard

<!-- One-paragraph description of what this system does and the problem it solves. -->

---

## Quickstart

```bash
# install dependencies
pip install -r requirements.txt

# run the server
python app.py
```

---

## API Reference

### POST /submit

Submit text content for attribution analysis.

Request body:

```json
{
  "text": "...",
  "creator_id": "..."
}
```

Response:

```json
{
  "content_id": "...",
  "attribution_result": "ai | human | uncertain",
  "confidence": 0.0,
  "label": "..."
}
```

---

### POST /appeal/:content_id

Contest a classification.

Request body:

```json
{
  "creator_id": "...",
  "reasoning": "..."
}
```

Response:

```json
{
  "appeal_id": "...",
  "content_id": "...",
  "status": "under_review"
}
```

---

### GET /log

Return the full audit log as an array of audit entries (see Audit Log section below).

---

## Detection Pipeline

<!-- Explain what each signal captures and why you chose it.
     Required: at least two signals, each explained. -->

### Signal A

### Signal B

### Fusion strategy

<!-- How the two signals are combined into a single attribution result. -->

---

## Confidence Scoring

<!-- Explain what the confidence score represents (0.0–1.0 scale).
     Explain how genuine uncertainty is modeled — why a 0.51 is meaningfully
     different from a 0.95. Explain how you tested that scores are not arbitrary. -->

---

## Transparency Labels

Three label variants are possible. The variant shown depends on the confidence score and attribution result.

### High-confidence AI

> Trigger condition: `attribution_result == "ai"` and `confidence >= X`
>
> Display text: <!-- exact text shown to the reader -->

### High-confidence Human

> Trigger condition: `attribution_result == "human"` and `confidence >= X`
>
> Display text: <!-- exact text shown to the reader -->

### Uncertain

> Trigger condition: `confidence < X`
>
> Display text: <!-- exact text shown to the reader -->

---

## Rate Limiting

<!-- Document the limits you chose and your reasoning for those specific values. -->

| Dimension | Value | Reasoning |
| --- | --- | --- |
| Window | | |
| Max requests per window | | |
| Scope | | |

---

## Audit Log

Every attribution decision and appeal is captured as a structured entry. At least 3 entries must be visible when running `GET /log`.

### Entry schema

| Field | Type | Description |
| --- | --- | --- |
| `id` | string | Unique entry identifier |
| `content_id` | string | The content this entry belongs to |
| `event_type` | string | `attribution_decision` or `appeal_filed` |
| `payload` | object | Event-specific data (result, confidence, signals, reasoning) |
| `timestamp` | string | ISO 8601 |

### Sample log output

```json
[
  {
    "id": "...",
    "content_id": "...",
    "event_type": "attribution_decision",
    "payload": {
      "attribution_result": "ai",
      "confidence": 0.0,
      "signals_used": []
    },
    "timestamp": "..."
  }
]
```

---

## Design Decisions & Trade-offs

<!-- Notable choices you made and why, including anything you deliberately left out. -->

---

## Known Limitations

<!-- Honest account of what this system gets wrong or doesn't handle. -->
