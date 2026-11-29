#!/usr/bin/env python3
"""Gate a report against the submission checklist before it goes out.

usage:
    python tools/report_lint.py findings/acme-idor/report.md
    python tools/report_lint.py report.md --platform hackerone --strict
    python tools/report_lint.py findings/*/report.md --json

Triagers read thousands of reports. The ones that get paid are complete, short,
and reproducible. This checks the mechanical half — the parts a machine can
verify — so the human half gets the attention.

Checks, in the order a triager hits them:

    title        a specific noun phrase, not "IDOR in app"
    summary      one paragraph, no marketing
    steps        numbered reproduction, 3+ steps
    requests     at least one request block with method and URL
    responses    at least one response block with a status
    impact       an attacker-gains sentence, not a bug-class name
    evidence     a path or attachment referenced
    scope        states the in-scope asset
    accounts     two-account language for authz bugs
    cvss         a vector or a score
    redaction    no obvious live cookies/tokens left in the text
    placeholders no TODO / TBD / <insert> left behind
    length       under the platform's practical ceiling

Standard library only. Exit code 1 when a required check fails and --strict is on.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REQUIRED = ("title", "summary", "steps", "requests", "responses", "impact", "evidence", "scope")
NICE = ("accounts", "cvss", "redaction", "placeholders", "length")

METHOD_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(https?://\S+|/\S+)")
STATUS_RE = re.compile(r"\b(?:HTTP/\d(?:\.\d)?\s*)?(200|201|202|204|301|302|400|401|403|404|405|409|422|429|500|502|503)\b")
CVSS_RE = re.compile(r"CVSS:[0-9.]+/AV:[A-Z]/[^\s|)]+|\bcvss[:\s]*\d\.\d|\b\d\.\d\s*\(?(?:low|medium|high|critical)\)?", re.I)
STEPS_RE = re.compile(r"^\s*(?:\d+[.)]|[-*]\s*\d+[.)])\s+\S", re.M)
PLACEHOLDER_RE = re.compile(r"\b(TODO|TBD|FIXME|XXX|<insert[^>]*>|\[insert[^]]*\]|lorem ipsum|your[_-]?payload)\b", re.I)
SECRET_RE = re.compile(
    r"(?:Cookie|Authorization|X-Api-Key|Set-Cookie)\s*:\s*(?!\*|REDACTED|redacted|<|\[)[^\s]{20,}",
    re.I,
)
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}")
TWO_ACCOUNT_RE = re.compile(r"\b(?:account\s*[AB]|user\s*[AB]|second account|another (?:account|user)|victim account|attacker account)\b", re.I)
IMPACT_RE = re.compile(
    r"\b(?:can (?:read|view|access|modify|delete|take over|enumerate|download|change)|"
    r"allows? (?:an?|any) (?:\w+ )?(?:attacker|user)|any (?:logged[- ]in|authenticated) user|"
    r"without (?:authentication|authorization|permission)|gains? (?:access|control)|"
    r"leaks?|exposes?)\b",
    re.I,
)
TITLE_BAD = re.compile(r"^(?:idor|bola|bug|vulnerability|issue|security (?:issue|bug))\b", re.I)


def sections(text: str) -> dict[str, str]:
    """Split on markdown headings; keep the body under each heading."""
    out: dict[str, str] = {}
    current = "_preamble"
    buf: list[str] = []
    for line in text.splitlines():
        if re.match(r"^#{1,4}\s+", line):
            out[current] = "\n".join(buf).strip()
            current = re.sub(r"^#{1,4}\s+", "", line).strip().lower()
            buf = []
        else:
            buf.append(line)
    out[current] = "\n".join(buf).strip()
    return out


def find(sections_map: dict[str, str], *names: str) -> str:
    for key, body in sections_map.items():
        for name in names:
            if name in key:
                return body
    return ""


def check(text: str, platform: str) -> list[dict]:
    secs = sections(text)
    results: list[dict] = []

    def add(name: str, ok: bool, detail: str, required: bool) -> None:
        results.append({"check": name, "ok": ok, "detail": detail, "required": required})

    title = ""
    for line in text.splitlines():
        if line.startswith("# "):
            title = line[2:].strip()
            break
    if not title:
        add("title", False, "no `# ` heading at the top", True)
    elif len(title) < 12:
        add("title", False, f"title too short: {title!r}", True)
    elif TITLE_BAD.match(title):
        add("title", False, "title opens with the bug class, not the thing affected", True)
    else:
        add("title", True, title, True)

    summary = find(secs, "summary", "description")
    if not summary:
        add("summary", False, "no summary/description section", True)
    elif len(summary.split()) < 20:
        add("summary", False, f"summary is {len(summary.split())} words — needs the what and the where", True)
    else:
        add("summary", True, f"{len(summary.split())} words", True)

    steps = find(secs, "steps", "reproduction", "repro", "poc")
    numbered = STEPS_RE.findall(steps or "")
    if len(numbered) < 3:
        add("steps", False, f"{len(numbered)} numbered steps — three is the floor", True)
    else:
        add("steps", True, f"{len(numbered)} steps", True)

    reqs = METHOD_RE.findall(text)
    if not reqs:
        add("requests", False, "no `METHOD https://...` line found", True)
    else:
        add("requests", True, f"{len(reqs)} request lines", True)

    statuses = STATUS_RE.findall(text)
    if not statuses:
        add("responses", False, "no HTTP status code anywhere", True)
    else:
        add("responses", True, f"statuses seen: {', '.join(sorted(set(statuses))[:8])}", True)

    impact = find(secs, "impact", "consequences", "security impact")
    body = impact or text
    if not IMPACT_RE.search(body):
        add("impact", False, "no attacker-gains sentence — say what they get, not what it is called", True)
    else:
        add("impact", True, "attacker-gain language present", True)

    evidence = find(secs, "evidence", "proof", "attachments", "screenshots")
    if not evidence and not re.search(r"findings/[\w\-./]+|\.(?:png|gif|mp4|har|http)\b", text):
        add("evidence", False, "no evidence path, attachment, or capture referenced", True)
    else:
        add("evidence", True, "evidence referenced", True)

    scope = find(secs, "scope", "asset", "affected")
    host = re.search(r"\b[a-z0-9][a-z0-9.\-]{2,}\.(?:com|net|org|io|co|app|dev|nl|de|eu|uk)\b", scope or text, re.I)
    if not scope and not host:
        add("scope", False, "does not name the in-scope asset", True)
    else:
        add("scope", True, (host.group(0) if host else "scope section present"), True)

    if TWO_ACCOUNT_RE.search(text):
        add("accounts", True, "two-account language present", False)
    else:
        add("accounts", False, "no two-account language — required for authz, ignore otherwise", False)

    cvss = CVSS_RE.search(text)
    add("cvss", bool(cvss), cvss.group(0) if cvss else "no CVSS vector or score", False)

    leaked = SECRET_RE.findall(text) or JWT_RE.findall(text)
    if leaked:
        add("redaction", False, f"{len(leaked)} live-looking secret(s) left in the report", False)
    else:
        add("redaction", True, "no unredacted cookies/tokens found", False)

    placeholders = PLACEHOLDER_RE.findall(text)
    if placeholders:
        add("placeholders", False, f"placeholders left: {', '.join(sorted(set(placeholders))[:5])}", False)
    else:
        add("placeholders", True, "none", False)

    ceiling = {"hackerone": 1200, "bugcrowd": 1500, "intigriti": 1200, "yeswehack": 1200}.get(platform, 1500)
    words = len(text.split())
    if words > ceiling:
        add("length", False, f"{words} words — over the {ceiling}-word practical ceiling for {platform or 'a report'}", False)
    else:
        add("length", True, f"{words} words", False)

    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="Lint a bug bounty report before submission.")
    ap.add_argument("reports", nargs="+", help="report markdown file(s)")
    ap.add_argument("--platform", default="", help="hackerone | bugcrowd | intigriti | yeswehack")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any required check fails")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    failed_required = 0
    all_results = {}
    for name in args.reports:
        path = Path(name)
        if not path.exists():
            print(f"no such file: {path}", file=sys.stderr)
            failed_required += 1
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        results = check(text, args.platform)
        all_results[str(path)] = results
        fails = [r for r in results if not r["ok"] and r["required"]]
        failed_required += len(fails)
        if not args.json:
            print(f"\n{path}")
            for row in results:
                mark = "ok  " if row["ok"] else ("FAIL" if row["required"] else "warn")
                print(f"  {mark}  {row['check']:<13} {row['detail']}")
            if fails:
                print(f"  blocked  {len(fails)} required failure(s)")
            else:
                print("  ready")

    if args.json:
        print(json.dumps(all_results, indent=2))

    if failed_required and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
