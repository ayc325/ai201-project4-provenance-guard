import json
import math
import os
import re
import string

from groq import Groq
from dotenv import load_dotenv

load_dotenv()

_groq_client = Groq(api_key=os.environ.get("GROQ_API_KEY"))

_LLM_SCORE_MAP = {
    ("ai",        "high"):   0.90,
    ("ai",        "medium"): 0.65,
    ("ai",        "low"):    0.45,
    ("human",     "high"):   0.10,
    ("human",     "medium"): 0.35,
    ("human",     "low"):    0.55,
    ("uncertain", "low"):    0.50,  # parse-failure fallback
}

_SYSTEM_PROMPT = """\
You are an expert at detecting AI-generated text. Analyze the text provided and \
classify it as either AI-generated or human-written.

AI-generated text typically shows: uniform sentence length, hedging phrases like \
"it is important to note" or "furthermore", generic transitions, consistent formal \
register, and lack of personal voice or specific lived details.

Human-written text typically shows: sentence length variation, personal anecdotes, \
informal language, unconventional punctuation, strong individual voice, and specific \
concrete details.

Return ONLY a JSON object with exactly these two fields:
- "result": "ai" if AI-generated, "human" if human-written
- "confidence": "high" (very sure), "medium" (reasonably sure), or "low" (genuinely uncertain)

Do not include any explanation or extra fields.\
"""

# Phrases characteristic of AI output
_AI_PHRASES = [
    "furthermore", "moreover", "it is important to note", "it is important to",
    "in conclusion", "it should be noted", "it is worth noting", "in addition,",
    "on the other hand,", "to summarize", "in summary,", "in terms of",
    "it is essential", "stakeholders", "paradigm shift", "utilize", "leverage",
    "transformative", "holistic", "consequently,", "as mentioned", "going forward",
    "it is crucial", "delve into", "multifaceted", "robust solution",
]

# Phrases characteristic of casual human writing
_HUMAN_PHRASES = [
    "lmao", "lol", "omg", "idk", "ngl", "tbh", "wtf", "bruh",
    "honestly?", "honestly!", "ok so", "haha", "smh", "lowkey", "highkey",
    "wont ", "dont ", "cant ", "wanna ", "gonna ", "ugh,", "wow,",
    "wait,", "i mean,", "like,", "probably not", "honestly i",
]


def classify_with_llm(text: str) -> dict:
    """
    Signal A: sends text to the Groq LLM and returns a structured classification.

    Output: { "result": "ai"|"human", "confidence": "high"|"medium"|"low",
              "llm_score": float (0.0–1.0, where 1.0 = definitely AI) }

    Parse failures return a neutral fallback (llm_score = 0.5) so the
    stylometric signal still drives the combined score rather than crashing.

    Blind spot: can be steered by framing; nondeterministic across calls.
    """
    try:
        response = _groq_client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
        )
        raw = response.choices[0].message.content
        parsed = json.loads(raw)
        result = parsed.get("result", "").lower().strip()
        confidence = parsed.get("confidence", "").lower().strip()
        llm_score = _LLM_SCORE_MAP.get((result, confidence), 0.5)
        return {"result": result, "confidence": confidence, "llm_score": llm_score}
    except Exception:
        return {"result": "uncertain", "confidence": "low", "llm_score": 0.5}


def compute_confidence(llm_result: dict, stylometric_score: float) -> dict:
    """
    Fuses Signal A (LLM classifier) and Signal B (stylometric heuristics) into a
    single attribution result and confidence score.

    Weights: 0.80 LLM + 0.20 stylometric.
    The LLM receives higher weight because it reads semantic meaning; stylometrics
    capture structural patterns that the LLM can miss. Weights were calibrated
    against test inputs during M4 — the original 0.60/0.40 split caused the
    stylometric signal's clustering (0.65–0.72 for short texts) to compress
    confidence scores below the reachable threshold.

    combined_score is 0.0–1.0 where 1.0 = definitely AI.
    confidence = abs(combined_score - 0.5) * 2
    Threshold for a high-confidence label: confidence >= 0.60 (updated from 0.70
    after calibration — see planning.md).
    """
    llm_score = llm_result.get("llm_score", 0.5)
    combined_score = round(0.80 * llm_score + 0.20 * stylometric_score, 4)
    attribution_result = "ai" if combined_score > 0.5 else "human"
    confidence = round(abs(combined_score - 0.5) * 2, 4)
    return {
        "attribution_result": attribution_result,
        "confidence": confidence,
        "combined_score": combined_score,
        "llm_score": llm_score,
        "stylometric_score": stylometric_score,
    }


def compute_stylometric_score(text: str) -> dict:
    """
    Signal B: measures three structural properties of text and returns a combined
    score on 0.0–1.0 where 1.0 means the text structurally resembles AI output.

    Features:
    1. Sentence length variance: AI writing tends toward uniform sentence lengths.
    2. Keyword markers: AI-specific phrases score toward 1.0; casual human markers
       score toward 0.0. Replaces the TTR neutralization used for short texts —
       keyword detection is more discriminative than TTR for texts under 80 words.
    3. Punctuation density: human writing (especially creative) uses punctuation
       expressively; AI output tends to be grammatically safe but flat.
    4. Type-token ratio (texts >= 80 words only): AI repeats common collocations;
       human writing is more lexically diverse.

    Blind spot: formal or conservative human writing (academic, L2 English, strict
    poetic forms) scores AI-like on features 1 and 3. Feature 2 partially
    compensates by checking for AI-specific hedging language.
    """
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    words = re.findall(r"\b\w+\b", text.lower())
    text_lower = text.lower()

    if len(sentences) < 2 or len(words) < 15:
        return {
            "sentence_len_variance_score": 0.5,
            "keyword_score": 0.5,
            "punctuation_density_score": 0.5,
            "type_token_ratio_score": None,
            "stylometric_score": 0.5,
            "note": "text too short for reliable stylometric analysis",
        }

    # Feature 1: sentence length variance
    # AI: low std dev (uniform length) → score near 1.0
    # Human: high std dev (variable length) → score near 0.0
    word_counts = [len(s.split()) for s in sentences]
    mean_wc = sum(word_counts) / len(word_counts)
    variance = sum((wc - mean_wc) ** 2 for wc in word_counts) / len(word_counts)
    std_dev = math.sqrt(variance)
    sent_var_score = max(0.0, min(1.0, 1.0 - (std_dev / 20.0)))

    # Feature 2: linguistic keyword markers
    # AI phrases push the score toward 1.0; human casual phrases push toward 0.0.
    # Net score of +4 AI phrases → 1.0; net of -4 human phrases → 0.0.
    ai_count = sum(1 for p in _AI_PHRASES if p in text_lower)
    human_count = sum(1 for p in _HUMAN_PHRASES if p in text_lower)
    net = ai_count - human_count
    keyword_score = max(0.0, min(1.0, 0.5 + net / 4.0))

    # Feature 3: punctuation density (punctuation chars / total chars)
    # AI: low density (grammatically safe) → score near 1.0
    # Human: higher density (expressive) → score near 0.0
    punct_count = sum(1 for c in text if c in string.punctuation)
    punct_density = punct_count / len(text)
    punct_score = max(0.0, min(1.0, 1.0 - (punct_density / 0.12)))

    # Feature 4: type-token ratio (only reliable for 80+ words)
    if len(words) >= 80:
        ttr = len(set(words)) / len(words)
        ttr_score = max(0.0, min(1.0, 1.0 - (ttr - 0.2) / 0.6))
        stylometric_score = round(
            (sent_var_score + keyword_score + punct_score + ttr_score) / 4, 4
        )
    else:
        ttr_score = None
        stylometric_score = round(
            (sent_var_score + keyword_score + punct_score) / 3, 4
        )

    return {
        "sentence_len_variance_score": round(sent_var_score, 4),
        "keyword_score": round(keyword_score, 4),
        "punctuation_density_score": round(punct_score, 4),
        "type_token_ratio_score": ttr_score,
        "stylometric_score": stylometric_score,
    }
