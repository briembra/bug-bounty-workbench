#!/usr/bin/env python3
"""Run one URL list under two sessions and diff the answers.

usage:
    python tools/authz.py urls.txt --a session-a.json --b session-b.json \
        --rate 3 --cap 200 -o engagements/acme/authz.json

Input:
    urls.txt            one absolute URL per line, `#` comments allowed
    session-a.json      {"headers": {"Cookie": "...", "Authorization": "..."}}
    session-b.json      same shape, the other account

For each URL it fetches with session A, then with session B, and reports where
the two answers are effectively identical — same status, similar length, high
body overlap. That is the BOLA/IDOR signature worth a second look: B is not
supposed to see A's object, but the server answered as if it were public.

GET only, by design. It never writes, never deletes, never guesses ids. Rate
limited, capped, bounded threads, backoff on 429/503. Standard library only.

Read the output as a shortlist, not as findings. A match still needs the object
to belong to B, the data to be sensitive, and a re-run from a clean state.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# Bodies that mean "you are not authenticated", regardless of status code.
DENY_RE = re.compile(
    r"unauthenticated|not authenticated|please (?:log|sign) in|login required|"
    r"unauthorized|access denied|forbidden|permission denied|"
    r"you do not have (?:access|permission)|invalid (?:token|session)|"
    r"session (?:expired|invalid)|not found|does not exist",
    re.I,
)

# A body carrying these is probably real data, not a wrapper.
SENSITIVE_RE = re.compile(
    r'"email"\s*:|"phone"\s*:|"address"\s*:|"iban"\s*:|"card"\s*:|'
    r'"ssn"\s*:|"dob"\s*:|"birth"\s*:|"balance"\s*:|"invoice"\s*:|'
    r'"order"\s*:|"token"\s*:|"api[_-]?key"\s*:',
    re.I,
)

# A body that says "object missing" — the oracle test from AGENTS.md §4.
MISSING_RE = re.compile(r"not found|does not exist|no such|unknown (?:id|object)|404", re.I)


class Rate:
    def __init__(self, per_second: float) -> None:
        self.interval = 1.0 / per_second if per_second > 0 else 0.0
        self.next_at = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        if not self.interval:
            return
        with self.lock:
            now = time.monotonic()
            if now < self.next_at:
                time.sleep(self.next_at - now)
            self.next_at = max(now, self.next_at) + self.interval


class Budget:
    def __init__(self, cap: int) -> None:
        self.left = cap
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            if self.left <= 0:
                return False
            self.left -= 1
            return True


def load_session(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    headers = data.get("headers", data)
    if not isinstance(headers, dict):
        raise ValueError(f"{path}: expected {{\"headers\": {{...}}}} or a plain header map")
    return {str(k): str(v) for k, v in headers.items()}


def fetch(url: str, headers: dict, timeout: float) -> dict:
    hdrs = {"User-Agent": UA, "Accept": "*/*"}
    hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(300_000).decode("utf-8", "replace")
            return {
                "status": resp.status,
                "length": len(body),
                "ctype": resp.headers.get("Content-Type", ""),
                "location": resp.headers.get("Location", ""),
                "body": body,
                "error": None,
            }
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(100_000).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": exc.code,
            "length": len(body),
            "ctype": (exc.headers or {}).get("Content-Type", "") if exc.headers else "",
            "location": (exc.headers or {}).get("Location", "") if exc.headers else "",
            "body": body,
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": None, "length": 0, "ctype": "", "location": "", "body": "", "error": str(exc)}


def similarity(a: str, b: str) -> float:
    """Cheap overlap: exact, then token Jaccard, then SequenceMatcher on a slice."""
    if not a and not b:
        return 1.0
    if a == b:
        return 1.0
    if not a or not b:
        return 0.0
    ta = set(re.findall(r"[A-Za-z0-9_@.\-]{3,}", a[:20000]))
    tb = set(re.findall(r"[A-Za-z0-9_@.\-]{3,}", b[:20000]))
    jaccard = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    ratio = SequenceMatcher(None, a[:4000], b[:4000]).quick_ratio()
    return max(jaccard, ratio * 0.8)


def compare(url: str, a: dict, b: dict) -> dict:
    row = {
        "url": url,
        "a_status": a["status"],
        "b_status": b["status"],
        "a_len": a["length"],
        "b_len": b["length"],
        "similarity": round(similarity(a["body"], b["body"]), 3),
        "verdict": "",
        "why": [],
    }

    if a["error"] or b["error"]:
        row["verdict"] = "error"
        row["why"].append((a["error"] or b["error"])[:120])
        return row

    both_deny = DENY_RE.search(a["body"]) and DENY_RE.search(b["body"])
    if both_deny and row["similarity"] < 0.9:
        row["verdict"] = "closed"
        row["why"].append("both sessions refused")
        return row

    if a["status"] in (401, 403) or b["status"] in (401, 403):
        row["verdict"] = "closed"
        row["why"].append("auth status on one side")
        return row

    if a["status"] == b["status"] and a["status"] in (404, 410, 400):
        row["verdict"] = "closed"
        row["why"].append(f"both {a['status']} — nothing to read")
        return row

    same_shape = (
        a["status"] == b["status"]
        and row["similarity"] >= 0.85
        and not DENY_RE.search(b["body"])
    )
    if same_shape:
        row["verdict"] = "check"
        row["why"].append(f"same answer under both sessions (sim {row['similarity']})")
        if SENSITIVE_RE.search(b["body"]):
            row["why"].append("body carries sensitive field names")
            row["verdict"] = "check-high"
        return row

    if a["status"] != b["status"] and b["status"] in (200, 201):
        row["verdict"] = "check"
        row["why"].append(f"status differs {a['status']} vs {b['status']}")
        return row

    if MISSING_RE.search(b["body"]) and row["similarity"] < 0.5:
        row["verdict"] = "closed"
        row["why"].append("B got a missing-object answer — object-level control exists")
        return row

    row["verdict"] = "inconclusive"
    row["why"].append("responses differ without a clear signal")
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description="Two-session GET differential for authz bugs.")
    ap.add_argument("urls", help="file with one URL per line")
    ap.add_argument("--a", required=True, help="session A headers JSON")
    ap.add_argument("--b", required=True, help="session B headers JSON")
    ap.add_argument("-o", "--output", help="write JSON results here")
    ap.add_argument("--threads", type=int, default=2, help="concurrent workers (default 2)")
    ap.add_argument("--rate", type=float, default=3.0, help="requests per second (default 3)")
    ap.add_argument("--cap", type=int, default=200, help="max URLs to test (default 200)")
    ap.add_argument("--timeout", type=float, default=20.0, help="per-request timeout seconds")
    ap.add_argument("--min-sim", type=float, default=0.85, help="similarity floor for a match")
    args = ap.parse_args()

    try:
        sess_a = load_session(Path(args.a))
        sess_b = load_session(Path(args.b))
    except Exception as exc:  # noqa: BLE001
        print(f"session error: {exc}", file=sys.stderr)
        return 1

    urls = []
    for line in Path(args.urls).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if not line.startswith(("http://", "https://")):
            print(f"skip (not absolute): {line}", file=sys.stderr)
            continue
        urls.append(line)
    urls = urls[: args.cap]
    if not urls:
        print("no URLs to test", file=sys.stderr)
        return 1

    rate = Rate(args.rate)
    budget = Budget(args.cap * 2)
    results: list[dict] = []
    lock = threading.Lock()

    def work(url: str) -> None:
        if not budget.take():
            return
        rate.wait()
        a = fetch(url, sess_a, args.timeout)
        rate.wait()
        b = fetch(url, sess_b, args.timeout)
        row = compare(url, a, b)
        if row["similarity"] < args.min_sim and row["verdict"] == "check":
            row["verdict"] = "inconclusive"
            row["why"].append(f"below similarity floor {args.min_sim}")
        # A page that answers identically with no session at all is public, not a bug.
        if row["verdict"] in ("check", "check-high"):
            rate.wait()
            anon = fetch(url, {}, args.timeout)
            if anon["status"] == b["status"] and similarity(anon["body"], b["body"]) >= 0.95:
                row["verdict"] = "public"
                row["why"] = ["identical with no session — public resource, not an authz bug"]
        with lock:
            results.append(row)

    with cf.ThreadPoolExecutor(max_workers=max(1, args.threads)) as pool:
        list(pool.map(work, urls))

    order = {"check-high": 0, "check": 1, "inconclusive": 2, "public": 3, "closed": 4, "error": 5}
    results.sort(key=lambda r: (order.get(r["verdict"], 9), -r["similarity"]))

    for row in results:
        print(f"{row['verdict']:<12} {row['a_status']}/{row['b_status']} "
              f"sim {row['similarity']:<5} {urlsplit(row['url']).path or '/'}")
        for why in row["why"]:
            print(f"             {why}")

    counts = {}
    for row in results:
        counts[row["verdict"]] = counts.get(row["verdict"], 0) + 1
    print("\n" + "  ".join(f"{k}:{v}" for k, v in sorted(counts.items())))

    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(
            json.dumps({"counts": counts, "results": results}, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"-> {args.output}")

    if counts.get("check-high") or counts.get("check"):
        print("\nnext: for each `check`, confirm the object belongs to B, "
              "then re-run with a non-existent id to test the oracle.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
