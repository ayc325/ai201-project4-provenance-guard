import math
import re
import string


def compute_stylometric_score(text: str) -> dict:
    """
    Measures three structural properties of text and returns a combined score
    on 0.0–1.0 where 1.0 means the text structurally resembles AI output.

    Features:
    - Sentence length variance: AI writing tends toward uniform sentence lengths.
    - Type-token ratio: AI text repeats common phrases; human writing is more lexically diverse.
    - Punctuation density: human writing (especially creative) uses punctuation expressively.

    Blind spot: formal or conservative human writing (academic, L2 English, strict poetic
    forms) scores AI-like on all three features. This is a known limitation.
    """
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    words = re.findall(r"\b\w+\b", text.lower())

    if len(sentences) < 2 or len(words) < 15:
        return {
            "sentence_len_variance_score": 0.5,
            "type_token_ratio_score": 0.5,
            "punctuation_density_score": 0.5,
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

    # Feature 2: type-token ratio (unique words / total words)
    # AI: low TTR (repetitive) → score near 1.0
    # Human: high TTR (diverse) → score near 0.0
    # TTR inflates for short texts (all words unique) — below 80 words it's not
    # discriminative, so we use 0.5 (neutral) to avoid polluting the aggregate.
    ttr = len(set(words)) / len(words)
    if len(words) < 80:
        ttr_score = 0.5
    else:
        ttr_score = max(0.0, min(1.0, 1.0 - (ttr - 0.2) / 0.6))

    # Feature 3: punctuation density (punctuation chars / total chars)
    # AI: low density (grammatically safe) → score near 1.0
    # Human: higher density (expressive) → score near 0.0
    punct_count = sum(1 for c in text if c in string.punctuation)
    punct_density = punct_count / len(text)
    punct_score = max(0.0, min(1.0, 1.0 - (punct_density / 0.12)))

    stylometric_score = round((sent_var_score + ttr_score + punct_score) / 3, 4)

    return {
        "sentence_len_variance_score": round(sent_var_score, 4),
        "type_token_ratio_score": round(ttr_score, 4),
        "punctuation_density_score": round(punct_score, 4),
        "stylometric_score": stylometric_score,
    }
