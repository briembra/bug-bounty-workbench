#!/usr/bin/env python3
"""One governed request: gate, pace, send, capture, verify.

usage:
    python tools/send.py GET https://api.example.com/v1/orders/42 \
        --scope scope.json --finding orders-bola
    python tools/send.py POST https://app.example.com/api/login \
        --json '{"u":"t","p":"t"}' --header "X-Tenant: acme" --finding login
    python tools/send.py GET https://lab.local/x --scope scope.json \
        --allow-private --no-redact --profile quiet
    python tools/send.py verify orders-bola --dir findings

Every request goes through the same four steps:
  1. gate   - tools/gate.py check against the declared scope. Out of scope is
              refused, not warned about. Loopback without --scope is the only
              exception.
  2. pace   - a per-host token bucket (quiet 2/s, balanced 5/s, aggressive 20/s)
              with jitter and bounded 429/503 backoff. State lives in
              .bbw/noise.json so separate invocations share one bucket.
  3. send   - a redirect is not followed. It is reported, the next hop is gated,
              and you decide whether to send the second request.
              DELETE, PUT and PATCH need --allow-write.
  4. record - request and response land in findings/<slug>/ with a sha256 each.
              Cookies, Authorization and API keys are replaced in the saved
              copy; an unredacted replay copy is kept unless --no-replay.

verify checks what the report will claim: both halves present, hashes intact,
and every quote in quote.txt present verbatim in a captured response.

Standard library only. This is a capture and pacing tool, not a scanner.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import json
import random
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from urllib.parse import urljoin, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate as gate_mod  # noqa: E402  (same directory, stdlib-only sibling)

PROFILES = {
    # requests per second, burst, jitter seconds
    "quiet": (2.0, 4, 0.25),
    "balanced": (5.0, 10, 0.12),
    "aggressive": (20.0, 40, 0.05),
}
NOISE_STATE = ".bbw/noise.json"
READ_CAP = 2 * 1024 * 1024
SENSITIVE = re.compile(
    r"^(cookie|set-cookie|authorization|proxy-authorization|x-api-key|api-key|"
    r"x-auth-token|x-csrf-token|x-xsrf-token)$", re.I)
WRITE_METHODS = {"DELETE", "PUT", "PATCH"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def is_loopback(host: str) -> bool:
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return all(gate_mod.is_private(ip) for ip in
                   {i[4][0] for i in socket.getaddrinfo(host, None,
                                                        proto=socket.IPPROTO_TCP)})
    except socket.gaierror:
        return False


# --- pacing -------------------------------------------------------------------

def load_noise() -> dict:
    try:
        return json.loads(Path(NOISE_STATE).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_noise(state: dict) -> None:
    path = Path(NOISE_STATE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def pace(host: str, profile: str) -> float:
    """Spend one token for host. Returns the seconds slept."""
    rate, burst, jitter = PROFILES[profile]
    state = load_noise()
    now = time.time()
    bucket = state.get(host, {"tokens": burst, "ts": now})
    tokens = min(burst, bucket["tokens"] + (now - bucket["ts"]) * rate)
    slept = 0.0
    if tokens < 1.0:
        slept = (1.0 - tokens) / rate
        time.sleep(slept)
        now = time.time()
        tokens = min(burst, tokens + slept * rate)
    tokens -= 1.0
    state[host] = {"tokens": tokens, "ts": now}
    save_noise(state)
    if jitter:
        extra = random.uniform(0, jitter)
        time.sleep(extra)
        slept += extra
    return slept


# --- capture ------------------------------------------------------------------

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def redact(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key, value in headers:
        if SENSITIVE.match(key):
            digest = hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:12]
            out.append((key, f"<redacted sha256:{digest} len={len(value)}>"))
        else:
            out.append((key, value))
    return out


def render_request(method: str, url: str, headers: list[tuple[str, str]], body: bytes) -> bytes:
    lines = [f"{method} {url} HTTP/1.1"]
    lines += [f"{k}: {v}" for k, v in headers]
    head = "\r\n".join(lines).encode("utf-8", "replace") + b"\r\n\r\n"
    return head + body


def render_response(status: int, reason: str, headers: list[tuple[str, str]],
                    body: bytes) -> bytes:
    lines = [f"HTTP/1.1 {status} {reason}"]
    lines += [f"{k}: {v}" for k, v in headers]
    head = "\r\n".join(lines).encode("utf-8", "replace") + b"\r\n\r\n"
    return head + body


def decode_body(raw: bytes, encoding: str) -> bytes:
    enc = (encoding or "").lower()
    try:
        if enc == "gzip":
            return gzip.decompress(raw)
        if enc == "deflate":
            return zlib.decompress(raw)
    except (OSError, zlib.error):
        return raw
    return raw


def next_index(folder: Path) -> int:
    nums = [int(m.group(1)) for p in folder.glob("*-request.http")
            if (m := re.match(r"(\d+)-request\.http$", p.name))]
    return max(nums, default=0) + 1


def record(folder: Path, index: int, method: str, url: str, status: int, reason: str,
           req_headers, req_body, resp_headers, resp_body, quote: str | None,
           redact_it: bool = True) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    shown = redact(req_headers) if redact_it else req_headers
    req_bytes = render_request(method, url, shown, req_body)
    resp_bytes = render_response(status, reason,
                                 redact(resp_headers) if redact_it else resp_headers,
                                 resp_body)
    (folder / f"{index:03d}-request.http").write_bytes(req_bytes)
    (folder / f"{index:03d}-response.http").write_bytes(resp_bytes)
    entry = {
        "index": index,
        "method": method,
        "url": url,
        "status": status,
        "request_sha256": sha256(req_bytes),
        "response_sha256": sha256(resp_bytes),
        "body_sha256": sha256(resp_body),
        "request_bytes": len(req_body),
        "response_bytes": len(resp_body),
        "captured": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with (folder / "capture.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
    if quote:
        qfile = folder / "quote.txt"
        existing = qfile.read_text(encoding="utf-8") if qfile.exists() else ""
        if quote not in existing:
            qfile.write_text((existing + "\n" + quote).strip() + "\n", encoding="utf-8")
    return entry


def save_replay(folder: Path, index: int, method: str, url: str,
                headers: list[tuple[str, str]], body: bytes) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    payload = {"method": method, "url": url, "headers": headers,
               "body_b64": base64.b64encode(body).decode("ascii")}
    (folder / f"{index:03d}-request.replay").write_text(
        json.dumps(payload, indent=2), encoding="utf-8")


# --- the request --------------------------------------------------------------

def send(args) -> int:
    method = args.method.upper()
    if method in WRITE_METHODS and not args.allow_write:
        print(f"deny: {method} can change state - pass --allow-write if that is intended",
              file=sys.stderr)
        return gate_mod.DENY

    parts = urlsplit(args.url)
    host = (parts.hostname or "").lower()
    if not host:
        print("error: no host in the URL", file=sys.stderr)
        return gate_mod.DENY

    if args.scope:
        decision = gate_mod.check(args.url, gate_mod.load_json(args.scope),
                                  do_dns=not args.no_dns,
                                  allow_private=args.allow_private)
    elif is_loopback(host):
        decision = gate_mod.Decision(gate_mod.ALLOW, "loopback without a scope file", host)
    else:
        print("deny: no --scope given and the host is not loopback - declare scope first",
              file=sys.stderr)
        return gate_mod.DENY
    print(f"gate  {decision}")
    if decision.action == gate_mod.DENY:
        return gate_mod.DENY
    if decision.action == gate_mod.ASK and not args.yes:
        print("ask   a human has to approve this one; re-run with --yes", file=sys.stderr)
        return gate_mod.ASK

    body = b""
    if args.json_body:
        text = args.json_body
        if text.startswith("@"):
            text = Path(text[1:]).read_text(encoding="utf-8")
        body = text.encode("utf-8")
    elif args.data:
        text = args.data
        if text.startswith("@"):
            body = Path(text[1:]).read_bytes()
        else:
            body = text.encode("utf-8")
    elif args.form:
        body = "&".join(args.form).encode("utf-8")

    headers: list[tuple[str, str]] = [("Host", parts.netloc), ("User-Agent", UA),
                                      ("Accept", "*/*")]
    if body and not args.form:
        headers.append(("Content-Type", "application/json"))
    if args.form:
        headers.append(("Content-Type", "application/x-www-form-urlencoded"))
    for raw in args.header:
        if ":" not in raw:
            print(f"error: header needs 'Name: value' - got {raw!r}", file=sys.stderr)
            return 2
        key, value = raw.split(":", 1)
        headers = [(k, v) for k, v in headers if k.lower() != key.strip().lower()]
        headers.append((key.strip(), value.strip()))
    headers.append(("Content-Length", str(len(body))))

    if args.dry_run:
        print(f"dry   {method} {args.url} ({len(body)} byte body, profile {args.profile})")
        return 0

    slept = pace(host, args.profile)
    if slept >= 0.01:
        print(f"pace  waited {slept:.2f}s on {host} ({args.profile})")

    context = ssl.create_default_context()
    if args.insecure:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(
        NoRedirect, urllib.request.HTTPSHandler(context=context))

    url = args.url
    attempt = 0
    while True:
        attempt += 1
        req = urllib.request.Request(url, data=body or None, method=method)
        for key, value in headers:
            req.add_header(key, value)
        try:
            resp = opener.open(req, timeout=args.timeout)
            raw = resp.read(READ_CAP)
            status, reason = resp.status, resp.reason
            resp_headers = list(resp.headers.items())
            location = resp.headers.get("Location")
            break
        except urllib.error.HTTPError as exc:
            raw = exc.read(READ_CAP)
            status, reason = exc.code, exc.reason
            resp_headers = list(exc.headers.items())
            location = exc.headers.get("Location")
            if status in (429, 503) and method in ("GET", "HEAD") and attempt <= args.retries:
                retry_after = exc.headers.get("Retry-After")
                wait = float(retry_after) if (retry_after or "").isdigit() else 2.0 ** attempt
                print(f"back  {status}, retrying in {wait:.1f}s (attempt {attempt})")
                time.sleep(min(wait, 30.0))
                continue
            break
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as exc:
            print(f"error: request failed: {exc}", file=sys.stderr)
            return 2

    decoded = decode_body(raw, dict(resp_headers).get("Content-Encoding", ""))
    if status in (301, 302, 303, 307, 308) and location:
        target = urljoin(url, location)
        hop = gate_mod.check(target, gate_mod.load_json(args.scope),
                             do_dns=not args.no_dns, allow_private=args.allow_private) \
            if args.scope else gate_mod.Decision(gate_mod.ALLOW, "loopback", target)
        print(f"redir {status} -> {target}")
        print(f"gate  {hop}")
        if hop.action == gate_mod.DENY:
            print("deny: redirect leaves scope, not followed", file=sys.stderr)
            return gate_mod.DENY

    folder = Path(args.dir) / args.finding
    index = next_index(folder)
    entry = record(folder, index, method, url, status, reason, headers, body,
                   resp_headers, decoded, args.quote, redact_it=not args.no_redact)
    if not args.no_replay:
        save_replay(folder, index, method, url, headers, body)

    print(f"done  {status} {reason} {len(decoded)} bytes")
    print(f"file  {folder / f'{index:03d}-request.http'}")
    print(f"file  {folder / f'{index:03d}-response.http'}")
    if args.quote:
        print(f"quote recorded ({len(args.quote)} chars) for verify")
    return 0


# --- verification -------------------------------------------------------------

def verify(args) -> int:
    folder = Path(args.dir) / args.slug
    manifest = folder / "capture.jsonl"
    if not manifest.exists():
        print(f"unverified: no capture.jsonl in {folder}", file=sys.stderr)
        return 1
    quotes = []
    qfile = folder / "quote.txt"
    if qfile.exists():
        quotes = [q.strip() for q in qfile.read_text(encoding="utf-8").splitlines() if q.strip()]

    problems: list[str] = []
    pairs = 0
    bodies: list[bytes] = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        req = folder / f"{entry['index']:03d}-request.http"
        resp = folder / f"{entry['index']:03d}-response.http"
        if not req.exists() or not resp.exists():
            problems.append(f"pair {entry['index']}: half missing")
            continue
        pairs += 1
        if sha256(req.read_bytes()) != entry["request_sha256"]:
            problems.append(f"pair {entry['index']}: request changed since capture")
        raw = resp.read_bytes()
        if sha256(raw) != entry["response_sha256"]:
            problems.append(f"pair {entry['index']}: response changed since capture")
        head, _, body = raw.partition(b"\r\n\r\n")
        bodies.append(body)
        if entry["status"] in (401, 403) and not args.allow_auth_wall:
            problems.append(f"pair {entry['index']}: status {entry['status']} - "
                            "an auth wall is closed, not a finding")
    if pairs == 0:
        problems.append("no complete request/response pair")

    for quote in quotes:
        blob = b"\n".join(bodies).decode("utf-8", "replace")
        if quote not in blob:
            problems.append(f"quote not found verbatim: {quote[:60]!r}")

    state = "verified" if not problems else "unverified"
    out = {
        "finding": args.slug,
        "state": state,
        "pairs": pairs,
        "quotes": len(quotes),
        "problems": problems,
        "checked": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (folder / "verify.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"{state}: {pairs} pair(s), {len(quotes)} quote(s)")
    for problem in problems:
        print(f"  - {problem}")
    print(f"file  {folder / 'verify.json'}")
    return 0 if state == "verified" else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Governed request with capture")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_send = sub.add_parser("send", help="send one request through the gate")
    p_send.add_argument("method", choices=("GET", "HEAD", "POST", "PUT", "PATCH",
                                           "OPTIONS", "DELETE"))
    p_send.add_argument("url")
    p_send.add_argument("--scope")
    p_send.add_argument("--finding", required=True, help="slug under --dir")
    p_send.add_argument("--dir", default="findings")
    p_send.add_argument("--header", action="append", default=[])
    p_send.add_argument("--data", help="raw body, or @file")
    p_send.add_argument("--json", dest="json_body", help="JSON body, or @file")
    p_send.add_argument("--form", action="append", default=[], help="k=v, repeatable")
    p_send.add_argument("--quote", help="string that must appear verbatim in the response")
    p_send.add_argument("--profile", choices=sorted(PROFILES), default="quiet")
    p_send.add_argument("--timeout", type=float, default=20.0)
    p_send.add_argument("--retries", type=int, default=2)
    p_send.add_argument("--no-dns", action="store_true")
    p_send.add_argument("--allow-private", action="store_true")
    p_send.add_argument("--allow-write", action="store_true")
    p_send.add_argument("--no-redact", action="store_true",
                        help="keep secrets in the saved copy (local only)")
    p_send.add_argument("--no-replay", action="store_true",
                        help="do not keep the unredacted replay file")
    p_send.add_argument("--insecure", action="store_true")
    p_send.add_argument("--yes", action="store_true", help="approve an ask verdict")
    p_send.add_argument("--dry-run", action="store_true")

    p_verify = sub.add_parser("verify", help="check a finding's evidence folder")
    p_verify.add_argument("slug")
    p_verify.add_argument("--dir", default="findings")
    p_verify.add_argument("--allow-auth-wall", action="store_true",
                          help="a capture of a closed 401/403 is allowed")

    args = ap.parse_args(argv)
    if args.cmd == "send":
        return send(args)
    return verify(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
