import uuid
from datetime import datetime, timezone
from flask import Flask, request, jsonify
from signals import classify_with_llm, compute_stylometric_score, compute_confidence

app = Flask(__name__)

content_records = {}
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
        "creator_id": creator_id,
        "event_type": "attribution_decision",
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
        "status": "classified",
        "timestamp": now,
    })

    return jsonify({
        "content_id": content_id,
        "attribution_result": attribution_result,
        "confidence": confidence,
        "label": label,
    }), 200


@app.route("/log", methods=["GET"])
def get_log():
    return jsonify({"entries": audit_log})


if __name__ == "__main__":
    app.run(debug=True, port=5001)
