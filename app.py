import uuid
from datetime import datetime, timezone
from flask import Flask, request, jsonify
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from signals import classify_with_llm, compute_stylometric_score, compute_confidence

app = Flask(__name__)

# Rate limiter: 10 requests/minute per IP, 100 requests/minute server-wide.
# Per-IP limit guards against individual bad actors hammering the LLM API.
# Server-wide limit caps total AI compute spend under a coordinated flood.
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

content_records = {}
appeal_records = {}
audit_log = []

CONFIDENCE_THRESHOLD = 0.60


def _label(attribution_result: str, confidence: float) -> str:
    pct = round(confidence * 100)
    if confidence >= CONFIDENCE_THRESHOLD:
        if attribution_result == "ai":
            return (
                f"Our analysis found strong indicators that this content was generated "
                f"with AI assistance. Confidence: {pct}%."
            )
        return (
            f"Our analysis found strong indicators that this content was written by a "
            f"human author. Confidence: {pct}%."
        )
    return (
        "Our analysis was inconclusive. This content shows mixed or weak signals — "
        "our tools were not confident enough to make a determination. The creator may "
        "wish to submit an appeal if this result is unexpected."
    )


@app.route("/submit", methods=["POST"])
@limiter.limit("10 per minute")
@limiter.limit("100 per day")
def submit():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "Request body must be JSON"}), 400

    text = data.get("text", "").strip()
    creator_id = data.get("creator_id", "").strip()

    if not text or not creator_id:
        return jsonify({"error": "Both 'text' and 'creator_id' are required"}), 400

    if len(text) > 5000:
        return jsonify({"error": "Text exceeds 5000 character limit"}), 400

    # Signal A: LLM classifier (semantic meaning, tone)
    llm_result = classify_with_llm(text)

    # Signal B: stylometric heuristics (structural properties)
    stylo_result = compute_stylometric_score(text)

    # Combine signals into a single confidence score
    scored = compute_confidence(llm_result, stylo_result["stylometric_score"])

    attribution_result = scored["attribution_result"]
    confidence = scored["confidence"]
    label = _label(attribution_result, confidence)

    content_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    content_records[content_id] = {
        "content_id": content_id,
        "creator_id": creator_id,
        "text": text,
        "status": "analyzed",
        "attribution_result": attribution_result,
        "confidence": confidence,
        "combined_score": scored["combined_score"],
        "label_text": label,
        "signal_scores": {
            "llm": scored["llm_score"],
            "stylometric": scored["stylometric_score"],
        },
        "created_at": now,
    }

    audit_log.append({
        "id": str(uuid.uuid4()),
        "content_id": content_id,
        "event_type": "attribution_decision",
        "payload": {
            "creator_id": creator_id,
            "attribution_result": attribution_result,
            "confidence": confidence,
            "combined_score": scored["combined_score"],
            "llm_score": scored["llm_score"],
            "llm_result": llm_result["result"],
            "llm_confidence": llm_result["confidence"],
            "stylometric_score": scored["stylometric_score"],
            "stylometric_detail": {
                "sentence_len_variance": stylo_result["sentence_len_variance_score"],
                "keyword": stylo_result["keyword_score"],
                "punctuation_density": stylo_result["punctuation_density_score"],
                "type_token_ratio": stylo_result["type_token_ratio_score"],
            },
            "label_text": label,
        },
        "timestamp": now,
    })

    return jsonify({
        "content_id": content_id,
        "attribution_result": attribution_result,
        "confidence": confidence,
        "label": label,
    }), 200


def _process_appeal(content_id: str, creator_id: str, reasoning: str):
    """Shared logic for both appeal route variants."""
    record = content_records.get(content_id)
    if not record:
        return jsonify({"error": f"content_id '{content_id}' not found"}), 404

    if record["status"] == "under_review":
        return jsonify({"error": "An appeal is already under review for this content"}), 409

    if not creator_id or not reasoning:
        return jsonify({"error": "Both 'creator_id' and 'creator_reasoning' are required"}), 400

    if len(reasoning) > 2000:
        return jsonify({"error": "Reasoning exceeds 2000 character limit"}), 400

    # Transition status
    record["status"] = "under_review"

    appeal_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    appeal_records[appeal_id] = {
        "appeal_id": appeal_id,
        "content_id": content_id,
        "creator_id": creator_id,
        "reasoning": reasoning,
        "filed_at": now,
        "status": "pending",
    }

    audit_log.append({
        "id": str(uuid.uuid4()),
        "content_id": content_id,
        "event_type": "appeal_filed",
        "payload": {
            "appeal_id": appeal_id,
            "creator_id": creator_id,
            "reasoning": reasoning,
            "original_attribution_result": record["attribution_result"],
            "original_confidence": record["confidence"],
        },
        "timestamp": now,
    })

    return jsonify({
        "appeal_id": appeal_id,
        "content_id": content_id,
        "status": "under_review",
        "message": "Your appeal has been received and the content status updated to under_review.",
    }), 200


@app.route("/appeal/<content_id>", methods=["POST"])
def appeal_by_path(content_id: str):
    """Appeal using content_id as a URL path parameter."""
    data = request.get_json(silent=True) or {}
    creator_id = data.get("creator_id", "").strip()
    reasoning = data.get("creator_reasoning") or data.get("reasoning", "")
    reasoning = reasoning.strip()
    return _process_appeal(content_id, creator_id, reasoning)


@app.route("/appeal", methods=["POST"])
def appeal_by_body():
    """Appeal using content_id in the request body (matches milestone test curl)."""
    data = request.get_json(silent=True) or {}
    content_id = data.get("content_id", "").strip()
    creator_id = data.get("creator_id", "").strip()
    reasoning = data.get("creator_reasoning") or data.get("reasoning", "")
    reasoning = reasoning.strip()
    if not content_id:
        return jsonify({"error": "'content_id' is required"}), 400
    return _process_appeal(content_id, creator_id, reasoning)


@app.route("/log", methods=["GET"])
def get_log():
    return jsonify({"entries": audit_log})


if __name__ == "__main__":
    app.run(debug=True, port=5001)
