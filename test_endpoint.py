"""Integration test client for the live /submit + /log endpoints.

Run while `python app.py` is serving:  ./.venv/bin/python test_endpoint.py
POSTs the four Milestone 4 calibration inputs, prints the combined result for
each, then fetches /log to confirm both signal scores were recorded.
"""

import json
import urllib.request

BASE = "http://localhost:5000"

TESTS = {
    "clearly_ai": (
        "Artificial intelligence represents a transformative paradigm shift in "
        "modern society. It is important to note that while the benefits of AI "
        "are numerous, it is equally essential to consider the ethical "
        "implications. Furthermore, stakeholders across various sectors must "
        "collaborate to ensure responsible deployment."
    ),
    "clearly_human": (
        "ok so i finally tried that new ramen place downtown and honestly? "
        "underwhelming. the broth was fine but they put WAY too much sodium in "
        "it and i was thirsty for like three hours after. my friend got the "
        "spicy version and said it was better. probably won't go back unless "
        "someone drags me there"
    ),
    "borderline_formal_human": (
        "The relationship between monetary policy and asset price inflation has "
        "been extensively studied in the literature. Central banks face a "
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


def post(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        return json.load(resp)


def get(path):
    with urllib.request.urlopen(BASE + path) as resp:
        return json.load(resp)


if __name__ == "__main__":
    print(f"{'input':>24}  {'groq':>5} {'stylo':>5} {'conf':>5}  band")
    print("-" * 64)
    for name, text in TESTS.items():
        r = post("/submit", {"text": text, "creator_id": "m4-" + name})
        s = r["signals"]
        warn = " [low_data]" if r["low_data_warning"] else ""
        print(f"{name:>24}  {s['groq_score']:>5.2f} "
              f"{s['stylometric_score']:>5.2f} {r['confidence']:>5.2f}  "
              f"{r['attribution']}{warn}")

    print("\n--- most recent /log entry (confirms both scores recorded) ---")
    print(json.dumps(get("/log")["entries"][0], indent=2))
