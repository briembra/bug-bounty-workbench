#!/usr/bin/env python3
"""Re-run a finding and record what happened this time.

usage:
    python tools/recheck.py orders-bola --dir findings --scope scope.json
    python tools/recheck.py login-mfa --dir findings --scope scope.json --profile quiet

A finding is only as good as its last re-run. Endpoints get hardened, parameters
change meaning, and a claim that was true on Tuesday is a retraction on Thursday.
This replays every captured request in the finding folder and compares the
answer with the one on record:

  still reproducible  same status, same body hash
  fixed              2xx before, 404/410/401/403 now (or the payload is gone)
  changed             the response moved - read the diff before writing anything
  cannot confirm      no replay file, a network error, or the gate said no

Writes recheck.json next to the evidence and appends one line to notes.md so the
history is visible without opening the folder.

Standard library only.
"""
from __future__ import annotations

import base64
import hashlib
import json
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate as gate_mod  # noqa: E402
import send as send_mod  # noqa: E402

FIXED = {401, 403, 404, 410}


def body_hash(raw: bytes, encoding: str) -> str:
    return hashlib.sha256(send_mod.decode_body(raw, encoding)).hexdigest()


def replay_one(item: dict, scope: dict | None, profile: str, timeout: float,
               allow_private: bool) -> dict:
    url = item["url"]
    if scope:
        decision = gate_mod.check(url, scope, allow_private=allow_private)
    else:
        decision = gate_mod.Decision(gate_mod.ALLOW, "no scope given", url)
    if decision.action == gate_mod.DENY:
        return {"index": item["index"], "verdict": "cannot confirm",
                "reason": f"gate denied: {decision.reason}"}

    host = (url.split("//", 1)[-1].split("/", 1)[0]).split(":")[0]
    send_mod.pace(host, profile)

    body = base64.b64decode(item.get("body_b64") or "")
    req = urllib.request.Request(url, data=body or None, method=item["method"])
    for key, value in item.get("headers", []):
        req.add_header(key, value)
    opener = urllib.request.build_opener(
        send_mod.NoRedirect,
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        resp = opener.open(req, timeout=timeout)
        status = resp.status
        raw = resp.read(send_mod.READ_CAP)
        encoding = dict(resp.headers.items()).get("Content-Encoding", "")
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read(send_mod.READ_CAP)
        encoding = dict(exc.headers.items()).get("Content-Encoding", "")
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as exc:
        return {"index": item["index"], "verdict": "cannot confirm",
                "reason": f"request failed: {exc}"}

    before = item.get("status")
    now_hash = body_hash(raw, encoding)
    was_ok = isinstance(before, int) and 200 <= before < 300
    if status == before and now_hash == item.get("body_sha256", now_hash):
        verdict = "still reproducible"
    elif was_ok and status in FIXED:
        verdict = "fixed"
    else:
        verdict = "changed"
    return {"index": item["index"], "verdict": verdict, "status_before": before,
            "status_now": status, "body_before": item.get("body_sha256"),
            "body_now": now_hash, "url": url}


def load_captures(folder: Path) -> tuple[list[dict], list[dict]]:
    manifest = folder / "capture.jsonl"
    if not manifest.exists():
        return [], []
    captures = [json.loads(line) for line in manifest.read_text(
        encoding="utf-8").splitlines() if line.strip()]
    replays: list[dict] = []
    for cap in captures:
        path = folder / f"{cap['index']:03d}-request.replay"
        if not path.exists():
            continue
        item = json.loads(path.read_text(encoding="utf-8"))
        item["index"] = cap["index"]
        item["status"] = cap.get("status")
        item["body_sha256"] = cap.get("body_sha256")
        replays.append(item)
    return captures, replays


def overall(results: list[dict]) -> str:
    verdicts = {r["verdict"] for r in results}
    if not results or verdicts == {"cannot confirm"}:
        return "cannot confirm"
    if verdicts == {"fixed"}:
        return "fixed"
    if "still reproducible" in verdicts:
        return "still reproducible"
    return "changed"


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Re-run a finding and record the verdict")
    ap.add_argument("slug")
    ap.add_argument("--dir", default="findings")
    ap.add_argument("--scope")
    ap.add_argument("--profile", choices=sorted(send_mod.PROFILES), default="quiet")
    ap.add_argument("--timeout", type=float, default=20.0)
    ap.add_argument("--allow-private", action="store_true")
    args = ap.parse_args(argv)

    folder = Path(args.dir) / args.slug
    captures, replays = load_captures(folder)
    if not captures:
        print(f"error: no capture.jsonl in {folder}", file=sys.stderr)
        return 1
    if not replays:
        print(f"error: no replay files in {folder} (captured with --no-replay?)",
              file=sys.stderr)
        return 1

    scope = gate_mod.load_json(args.scope) if args.scope else None
    results = [replay_one(item, scope, args.profile, args.timeout, args.allow_private)
               for item in replays]
    state = overall(results)
    out = {"finding": args.slug, "verdict": state, "results": results,
           "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (folder / "recheck.json").write_text(json.dumps(out, indent=2), encoding="utf-8")

    for r in results:
        line = f"  pair {r['index']:03d}  {r['verdict']}"
        if "status_now" in r:
            line += f"  ({r.get('status_before')} -> {r.get('status_now')})"
        if r.get("reason"):
            line += f"  {r['reason']}"
        print(line)
    print(f"{state}")
    with (folder / "notes.md").open("a", encoding="utf-8") as fh:
        fh.write(f"- recheck {out['checked']}: {state} "
                 f"({len(results)} pair(s))\n")
    print(f"file  {folder / 'recheck.json'}")
    return 0 if state in ("still reproducible", "changed") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
