"""Milestone 5 verification: labels vary, appeals work, log is complete.

Run while `python app.py` is serving:  ./.venv/bin/python test_m5.py
(Does NOT test rate limiting — that needs a fresh limiter window; see README /
the dedicated rate-limit step.)
"""

import json
import urllib.error
import urllib.request

BASE = "http://localhost:5000"

BAND_INPUTS = {
    "expect_ai": (
        "Artificial intelligence represents a transformative paradigm shift in "
        "modern society. It is important to note that the benefits are numerous, "
        "yet stakeholders across various sectors must collaborate to ensure the "
        "responsible and ethical deployment of these powerful systems."
    ),
    "expect_human": (
        "ok so i finally tried that ramen place everyone wont shut up about lol. "
        "honestly? mid. the broth was fine but 18 bucks?? my friend liked it tho "
        "so idk maybe its just me, dragging her back next week regardless"
    ),
    "expect_uncertain": (
        "I've been thinking a lot about remote work lately. There are genuine "
        "tradeoffs — flexibility and no commute on one side, isolation and "
        "blurred boundaries on the other. Studies show productivity varies."
    ),
}


def post(path, payload):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def get(path):
    with urllib.request.urlopen(BASE + path) as resp:
        return json.load(resp)


if __name__ == "__main__":
    print("=== 1. Transparency label varies by confidence ===")
    ids = {}
    for name, text in BAND_INPUTS.items():
        _, r = post("/submit", {"text": text, "creator_id": name})
        ids[name] = r["content_id"]
        first_line = r["label"].splitlines()[0]
        print(f"{name:>17}: conf={r['confidence']:.2f}  "
              f"variant={r['label_variant']:>13}  | {first_line}")

    print("\n=== 2. Appeal a classification (uses the 'expect_human' id) ===")
    target = ids["expect_human"]
    status, r = post("/appeal", {
        "content_id": target,
        "creator_reasoning": (
            "I wrote this myself from personal experience. I am a non-native "
            "English speaker and my style may appear more formal than typical."
        ),
    })
    print(f"HTTP {status}: {json.dumps(r)}")

    print("\n=== 3. Audit log reflects the appeal + is complete ===")
    entries = get("/log")["entries"]
    print(f"total entries: {len(entries)}")
    appealed = next(e for e in entries if e["content_id"] == target)
    print(json.dumps(appealed, indent=2))

    print("\n=== 4. Error handling ===")
    print("unknown content_id ->", post("/appeal",
          {"content_id": "does-not-exist", "creator_reasoning": "x"})[0])
    print("creator_id mismatch ->", post("/appeal",
          {"content_id": target, "creator_reasoning": "x",
           "creator_id": "someone-else"})[0])
