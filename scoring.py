"""Confidence scoring for Provenance Guard.

Combines Signal 1 (Groq) and Signal 2 (stylometric) into a single calibrated
confidence score in [0,1] (1.0 = AI, 0.0 = human) and maps it to an attribution
band. Implements the weights, short-text adjustment, and thresholds defined in
planning.md > Combining Signals + Uncertainty Representation.
"""

# Weights: the LLM signal captures semantic coherence (richer), stylometrics
# corroborates but false-positives on structured human writing, so 60/40.
GROQ_WEIGHT = 0.6
STYLO_WEIGHT = 0.4

# Short text (<100 words): stylometric variance is unreliable, so down-weight
# it further and let the LLM dominate.
SHORT_TEXT_WORDS = 100
SHORT_GROQ_WEIGHT = 0.8
SHORT_STYLO_WEIGHT = 0.2

# Attribution bands. The uncertain band is intentionally wide because false
# positives (flagging a human) are worse than false negatives here.
HUMAN_MAX = 0.35   # <= 0.35  -> likely_human
AI_MIN = 0.65      # >= 0.65  -> likely_ai


def attribution_band(confidence):
    if confidence >= AI_MIN:
        return "likely_ai"
    if confidence <= HUMAN_MAX:
        return "likely_human"
    return "uncertain"


def combine_signals(groq_score, stylometric_score, word_count):
    """Blend the two signal scores into a confidence score + attribution.

    Returns a dict with the confidence, the attribution band, the weights
    actually used, and a low_data_warning flag for short texts.
    """
    is_short = word_count < SHORT_TEXT_WORDS
    if is_short:
        gw, sw = SHORT_GROQ_WEIGHT, SHORT_STYLO_WEIGHT
    else:
        gw, sw = GROQ_WEIGHT, STYLO_WEIGHT

    confidence = gw * groq_score + sw * stylometric_score
    confidence = round(max(0.0, min(1.0, confidence)), 4)

    return {
        "confidence": confidence,
        "attribution": attribution_band(confidence),
        "weights": {"groq": gw, "stylometric": sw},
        "low_data_warning": is_short,
    }


if __name__ == "__main__":
    # End-to-end calibration check: run both signals + the combiner on the four
    # Milestone 4 test inputs and confirm scores land in the expected bands.
    from signals import groq_signal, stylometric_signal

    TEST_INPUTS = {
        "clearly_ai": (
            "Artificial intelligence represents a transformative paradigm shift "
            "in modern society. It is important to note that while the benefits "
            "of AI are numerous, it is equally essential to consider the ethical "
            "implications. Furthermore, stakeholders across various sectors must "
            "collaborate to ensure responsible deployment."
        ),
        "clearly_human": (
            "ok so i finally tried that new ramen place downtown and honestly? "
            "underwhelming. the broth was fine but they put WAY too much sodium "
            "in it and i was thirsty for like three hours after. my friend got "
            "the spicy version and said it was better. probably won't go back "
            "unless someone drags me there"
        ),
        "borderline_formal_human": (
            "The relationship between monetary policy and asset price inflation "
            "has been extensively studied in the literature. Central banks face a "
            "fundamental tension between their mandate for price stability and the "
            "unintended consequences of prolonged low interest rates on equity and "
            "real estate valuations."
        ),
        "borderline_edited_ai": (
            "I've been thinking a lot about remote work lately. There are genuine "
            "tradeoffs — flexibility and no commute on one side, isolation and "
            "blurred work-life boundaries on the other. Studies show productivity "
            "varies widely by individual and role type."
        ),
    }

    print(f"{'input':>24}  {'groq':>5} {'stylo':>5} {'conf':>5}  band")
    print("-" * 60)
    for name, text in TEST_INPUTS.items():
        g = groq_signal(text)["groq_score"]
        s = stylometric_signal(text)
        combined = combine_signals(g, s["stylometric_score"], s["word_count"])
        warn = " [low_data]" if combined["low_data_warning"] else ""
        print(f"{name:>24}  {g:>5.2f} {s['stylometric_score']:>5.2f} "
              f"{combined['confidence']:>5.2f}  {combined['attribution']}{warn}")
