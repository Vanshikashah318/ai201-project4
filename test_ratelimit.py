"""Rate-limit verification for POST /submit (limit: 10 per minute per IP).

Run against a freshly started server for clean evidence:
    ./.venv/bin/python test_ratelimit.py
Sends 12 rapid submissions; expect ten 200s then 429s.
"""

import json
import urllib.error
import urllib.request

BASE = "http://localhost:5000"
PAYLOAD = json.dumps({
    "text": "This is a test submission for rate limit testing purposes only.",
    "creator_id": "ratelimit-test",
}).encode()


def fire():
    req = urllib.request.Request(
        BASE + "/submit", data=PAYLOAD,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


if __name__ == "__main__":
    codes = [fire() for _ in range(12)]
    for i, code in enumerate(codes, 1):
        print(f"request {i:>2}: {code}")
    print(f"\n200s: {codes.count(200)}   429s: {codes.count(429)}")
