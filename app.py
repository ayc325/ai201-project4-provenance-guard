import uuid
from datetime import datetime, timezone
from flask import Flask, request, jsonify
from signals import compute_stylometric_score

app = Flask(__name__)

content_records = {}
audit_log = []


def _label(attribution_result: str, confidence: float) -> str:
    if confidence >= 0.70:
        if attribution_result == "ai":
            return (
                f"Our analysis found strong indicators that this content was generated "
                f"with AI assistance. Confidence: {round(confidence * 100)}%."
            )
        return (
            f"Our analysis found strong indicators that this content was written by a "
            f"human author. Confidence: {round(confidence * 100)}%."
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

    stylo = compute_stylometric_score(text)
    stylometric_score = stylo["stylometric_score"]

    # M3: single-signal scoring; LLM signal (M4) will be combined via weighted average.
    combined_score = stylometric_score
    attribution_result = "ai" if combined_score > 0.5 else "human"
    confidence = round(abs(combined_score - 0.5) * 2, 4)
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
        "combined_score": combined_score,
        "label_text": label,
        "signal_scores": {"stylometric": stylometric_score, "llm": None},
        "created_at": now,
    }

    audit_log.append({
        "id": str(uuid.uuid4()),
        "content_id": content_id,
        "creator_id": creator_id,
        "event_type": "attribution_decision",
        "attribution_result": attribution_result,
        "confidence": confidence,
        "stylometric_score": stylometric_score,
        "llm_score": None,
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
