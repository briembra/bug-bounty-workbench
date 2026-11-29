#!/usr/bin/env python3
"""Extract endpoints from a JS bundle, and diff two bundles or two inventories.

usage:
    python tools/jsdiff.py app.js -o endpoints.txt
    python tools/jsdiff.py app.js --markdown engagements/acme/js-map.md
    python tools/jsdiff.py old.js new.js --added --markdown engagements/acme/new-surface.md
    python tools/jsdiff.py old-inventory.json new-inventory.json --inventory-diff

Why this exists: new surface is where the bugs are, and new surface is easiest to
see as a diff. Ship a release, diff the bundle, read what appeared. The same file
also does the first mapping pass — a minified bundle leaks every route, every
query param name, and every backend host it talks to.

Reads .js/.mjs/.ts (as text, no execution) and the JSON inventory written by
`tools/har.py`. Standard library only, never touches the network.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Absolute URLs, including ones built into string literals.
ABS_URL_RE = re.compile(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{4,200}")

# Path literals: "/api/v2/orders" and similar. Reject things that look like a
# file extension or a regex fragment more than a route.
PATH_RE = re.compile(r"""["'`](/(?:[A-Za-z0-9_.\-{}:$]*/)*[A-Za-z0-9_.\-{}:$]{2,80})["'`]""")

# fetch("..."), axios.get("..."), $.ajax({url:"..."}), request("...")
CALL_RE = re.compile(
    r"""(?:fetch|axios(?:\.\w+)?|\.open|request|ajax|\$\.(?:get|post|ajax)|http(?:s)?\.(?:get|post|put|delete))"""
    r"""\s*\(\s*["'`]([^"'`]{3,200})["'`]""",
    re.I,
)

HOST_RE = re.compile(r"https?://([A-Za-z0-9.\-]+\.[A-Za-z]{2,})")

# Things that are almost always noise in a bundle.
NOISE = (
    "w3.org", "schema.org", "reactjs.org", "mozilla.org", "github.com/facebook",
    "npmjs.com", "json-schema.org", "creativecommons.org", "googleapis.com/auth",
    "gstatic.com", "google-analytics.com", "googletagmanager.com",
)

EXT_RE = re.compile(r"\.(?:js|mjs|css|png|jpe?g|gif|svg|webp|ico|woff2?|ttf|eot|map|json|txt|xml|pdf)$", re.I)


def norm(path: str) -> str:
    """Collapse ids so /orders/123 and /orders/456 are one route."""
    path = path.split("?")[0].split("#")[0]
    path = re.sub(r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)", "/{uuid}", path)
    path = re.sub(r"/\d+(?=/|$)", "/{id}", path)
    path = re.sub(r"/[0-9a-f]{16,}(?=/|$)", "/{hex}", path)
    return path.rstrip("/") or "/"


def from_js(text: str) -> dict:
    hosts = {h for h in HOST_RE.findall(text) if not any(n in h for n in NOISE)}
    urls = {u for u in ABS_URL_RE.findall(text) if not any(n in u for n in NOISE)}
    calls = {c for c in CALL_RE.findall(text) if not EXT_RE.search(c)}
    paths = set()
    for literal in PATH_RE.findall(text):
        if EXT_RE.search(literal):
            continue
        if literal.count("/") < 1 or len(literal) > 90:
            continue
        paths.add(literal)
    paths |= {c for c in calls if c.startswith("/")}
    return {
        "hosts": sorted(hosts),
        "urls": sorted(urls)[:400],
        "paths": sorted({norm(p) for p in paths}),
        "calls": sorted(calls)[:400],
    }


def from_inventory(data: dict) -> dict:
    endpoints = set()
    hosts = set()
    for entry in data.get("endpoints", []):
        path = entry.get("path", "")
        method = entry.get("method", "GET")
        if path:
            endpoints.add(f"{method} {norm(path)}")
        if entry.get("host"):
            hosts.add(entry["host"])
    return {"endpoints": sorted(endpoints), "hosts": sorted(hosts)}


def diff_sets(old: set[str], new: set[str]) -> tuple[list[str], list[str], list[str]]:
    return sorted(new - old), sorted(old - new), sorted(old & new)


def markdown_jsdiff(name_a: str, name_b: str, a: dict, b: dict) -> str:
    added_p, removed_p, _ = diff_sets(set(a["paths"]), set(b["paths"]))
    added_h, removed_h, _ = diff_sets(set(a["hosts"]), set(b["hosts"]))
    lines = [f"# JS surface diff — `{name_a}` → `{name_b}`", ""]
    lines.append(f"## New paths ({len(added_p)})")
    lines += [f"- `{p}`" for p in added_p[:120]] or ["- none"]
    lines += ["", f"## Removed paths ({len(removed_p)})"]
    lines += [f"- `{p}`" for p in removed_p[:60]] or ["- none"]
    lines += ["", f"## New hosts ({len(added_h)})"]
    lines += [f"- `{h}`" for h in added_h[:40]] or ["- none"]
    lines += ["", "## Next", "", "- New paths first: `/bbw-idor`, `/bbw-auth`, then the class the path suggests.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Extract endpoints from JS, diff two bundles.")
    ap.add_argument("files", nargs="+", help="one JS file to extract, or two to diff")
    ap.add_argument("-o", "--output", help="write extracted endpoints or diff JSON here")
    ap.add_argument("--markdown", help="write a markdown report here")
    ap.add_argument("--added", action="store_true", help="print only what is new in the second file")
    ap.add_argument("--inventory-diff", action="store_true", help="treat inputs as har.py JSON inventories")
    ap.add_argument("--include-hosts", action="store_true", help="also print hosts")
    args = ap.parse_args()

    if len(args.files) > 2:
        print("give one file to extract, or two to diff", file=sys.stderr)
        return 1

    def load(path: str) -> dict:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        if args.inventory_diff or text.lstrip().startswith("{") and "\"endpoints\"" in text[:2000]:
            try:
                return from_inventory(json.loads(text))
            except json.JSONDecodeError:
                pass
        return from_js(text)

    if len(args.files) == 1:
        data = load(args.files[0])
        payload = json.dumps(data, indent=2)
        if args.output:
            Path(args.output).parent.mkdir(parents=True, exist_ok=True)
            Path(args.output).write_text(payload + "\n", encoding="utf-8")
            print(f"paths {len(data['paths'])}  hosts {len(data['hosts'])}  urls {len(data['urls'])} -> {args.output}")
        else:
            print(payload)
        if args.markdown:
            lines = [f"# JS surface — `{args.files[0]}`", "", "## Paths", ""]
            lines += [f"- `{p}`" for p in data["paths"][:200]] or ["- none"]
            if data["hosts"]:
                lines += ["", "## Hosts", ""] + [f"- `{h}`" for h in data["hosts"][:60]]
            if data["urls"]:
                lines += ["", "## Absolute URLs", ""] + [f"- `{u}`" for u in data["urls"][:80]]
            Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
            Path(args.markdown).write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"map -> {args.markdown}")
        return 0

    a = load(args.files[0])
    b = load(args.files[1])
    key_a = "endpoints" if "endpoints" in a else "paths"
    key_b = "endpoints" if "endpoints" in b else "paths"
    added, removed, same = diff_sets(set(a[key_a]), set(b[key_b]))
    added_h, removed_h, _ = diff_sets(set(a["hosts"]), set(b["hosts"]))

    print(f"new: {len(added)}  gone: {len(removed)}  unchanged: {len(same)}")
    if added_h:
        print(f"new hosts: {', '.join(added_h[:20])}")
    if args.added:
        for item in added:
            print(item)
    else:
        for item in added:
            print(f"+ {item}")
        for item in removed:
            print(f"- {item}")

    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps({
            "added": added, "removed": removed, "new_hosts": added_h, "gone_hosts": removed_h,
        }, indent=2) + "\n", encoding="utf-8")
        print(f"-> {args.output}")

    if args.markdown:
        if "endpoints" in a:
            lines = [f"# Inventory diff — `{args.files[0]}` → `{args.files[1]}`", ""]
            lines += [f"## New endpoints ({len(added)})", ""]
            lines += [f"- `{e}`" for e in added[:150]] or ["- none"]
            lines += ["", f"## Removed ({len(removed)})", ""]
            lines += [f"- `{e}`" for e in removed[:60]] or ["- none"]
            lines += ["", "## Next", "", "- `/bbw-idor` and `/bbw-auth` on the new rows first.", ""]
            body = "\n".join(lines)
        else:
            body = markdown_jsdiff(args.files[0], args.files[1], a, b)
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(body + "\n", encoding="utf-8")
        print(f"map -> {args.markdown}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
