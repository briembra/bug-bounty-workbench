#!/usr/bin/env python3
"""Two-account permission matrix from HAR captures.

usage:
    python tools/matrix.py --har admin=admin.har --har user=user.har -o matrix.json
    python tools/matrix.py --har tenant-a=a.har --har tenant-b=b.har --min-status

Reads one HAR per role or tenant (browser devtools export, or the output of a
capture session), normalises every path so ids collapse to {id}, and compares
what each role actually got back. The interesting rows are not the 401s you
expected; they are:

  authz-gap      one role gets 2xx, another gets 401/403 on the same normalised
                 path. That is the shape of a missing object or function check.
  bola-candidate both roles get 2xx on a path with {id} in it. Prove it with an
                 id belonging to the other role, not with your own.
  write-candidate a non-GET endpoint answered 2xx for a role that should only
                 read. Mass assignment and function-level authz live here.
  hidden-surface a path only one role ever calls. Often the admin surface, and
                 often reachable by the other role.

A matrix is a map, not a finding. Every row needs a request that proves it.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
HEX = re.compile(r"\b[0-9a-f]{16,}\b", re.I)
INT = re.compile(r"(?<=/)\d+(?=/|$)")
B64ISH = re.compile(r"\b[A-Za-z0-9_-]{24,}\b")
OK = range(200, 300)
DENIED = {401, 403}


def normalize_path(path: str) -> str:
    path = UUID.sub("{uuid}", path)
    path = HEX.sub("{hex}", path)
    path = INT.sub("{id}", path)
    path = B64ISH.sub("{token}", path)
    return path or "/"


def key_for(method: str, url: str) -> str:
    parts = urlsplit(url)
    return f"{method.upper()} {parts.hostname or ''}{normalize_path(parts.path)}"


def load_har(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        print(f"error: {path} not found", file=sys.stderr)
        raise SystemExit(2)
    except json.JSONDecodeError as exc:
        print(f"error: {path} is not a HAR: {exc}", file=sys.stderr)
        raise SystemExit(2)


def body_size(entry: dict) -> int:
    content = entry.get("response", {}).get("content", {}) or {}
    size = content.get("size")
    if isinstance(size, int):
        return size
    return len(content.get("text") or "")


def read_roles(pairs: list[str]) -> dict[str, dict[str, dict]]:
    roles: dict[str, dict[str, dict]] = {}
    for pair in pairs:
        if "=" not in pair:
            print(f"error: --har needs role=path, got {pair!r}", file=sys.stderr)
            raise SystemExit(2)
        role, path = pair.split("=", 1)
        entries = load_har(path).get("log", {}).get("entries", [])
        bucket: dict[str, dict] = {}
        for entry in entries:
            request = entry.get("request", {}) or {}
            response = entry.get("response", {}) or {}
            url = request.get("url") or ""
            if not url:
                continue
            key = key_for(request.get("method", "GET"), url)
            status = int(response.get("status") or 0)
            row = bucket.setdefault(key, {"count": 0, "statuses": [], "sizes": [],
                                          "sample": url})
            row["count"] += 1
            row["statuses"].append(status)
            row["sizes"].append(body_size(entry))
        roles[role] = bucket
    return roles


def analyse(roles: dict[str, dict[str, dict]]) -> dict:
    names = list(roles)
    keys = sorted({k for bucket in roles.values() for k in bucket})
    rows = []
    for key in keys:
        per_role = {}
        for role in names:
            row = roles[role].get(key)
            if not row:
                per_role[role] = None
                continue
            statuses = row["statuses"]
            per_role[role] = {
                "count": row["count"],
                "statuses": sorted(set(statuses)),
                "min": min(statuses),
                "max": max(statuses),
                "bytes": max(row["sizes"]),
                "sample": row["sample"],
                "ok": any(s in OK for s in statuses),
                "denied": all(s in DENIED for s in statuses),
            }
        rows.append({"endpoint": key, "roles": per_role})
    return {"roles": names, "endpoints": rows}


def verdicts(matrix: dict) -> dict[str, list[dict]]:
    roles = matrix["roles"]
    out: dict[str, list[dict]] = {k: [] for k in
                                  ("authz-gap", "bola-candidate", "write-candidate",
                                   "hidden-surface")}
    for row in matrix["endpoints"]:
        key = row["endpoint"]
        per = row["roles"]
        present = {r: v for r, v in per.items() if v}
        if len(present) >= 2:
            ok_roles = [r for r, v in present.items() if v["ok"]]
            denied_roles = [r for r, v in present.items() if v["denied"]]
            if ok_roles and denied_roles:
                out["authz-gap"].append({
                    "endpoint": key, "ok": ok_roles, "denied": denied_roles,
                    "sample": next(iter(present.values()))["sample"]})
        if "{id}" in key or "{uuid}" in key:
            both = [r for r, v in present.items() if v["ok"]]
            if len(both) >= 2:
                out["bola-candidate"].append({
                    "endpoint": key, "roles": both,
                    "sample": next(iter(present.values()))["sample"]})
        method = key.split(" ", 1)[0]
        if method not in ("GET", "HEAD", "OPTIONS"):
            ok_roles = [r for r, v in present.items() if v["ok"]]
            if ok_roles:
                out["write-candidate"].append({
                    "endpoint": key, "roles": ok_roles,
                    "sample": next(iter(present.values()))["sample"]})
        if len(present) == 1 and len(roles) >= 2:
            role = next(iter(present))
            out["hidden-surface"].append({
                "endpoint": key, "only": role,
                "sample": present[role]["sample"]})
    return out


def print_table(matrix: dict, found: dict, limit: int) -> None:
    print(f"{'endpoint':<58} " + " ".join(f"{r:>12}" for r in matrix["roles"]))
    for row in matrix["endpoints"][:limit]:
        cells = []
        for role in matrix["roles"]:
            cell = row["roles"].get(role)
            cells.append(f"{'/'.join(str(s) for s in cell['statuses']):>12}" if cell else f"{'-':>12}")
        print(f"{row['endpoint'][:58]:<58} " + " ".join(cells))
    if len(matrix["endpoints"]) > limit:
        print(f"... {len(matrix['endpoints']) - limit} more in the JSON")

    titles = {
        "authz-gap": "authz gap: one role allowed, another denied on the same path",
        "bola-candidate": "object id in path, both roles allowed - test the other role's id",
        "write-candidate": "non-GET that answered 2xx",
        "hidden-surface": "called by only one role",
    }
    for kind, items in found.items():
        if not items:
            continue
        print(f"\n{titles[kind]} ({len(items)})")
        for item in items[:limit]:
            detail = ", ".join(f"{k}={v}" for k, v in item.items()
                               if k not in ("endpoint", "sample"))
            print(f"  {item['endpoint'][:70]:<70} {detail}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Role matrix from HAR captures")
    ap.add_argument("--har", action="append", required=True,
                    help="role=path.har, repeat once per role or tenant")
    ap.add_argument("-o", "--output", default="matrix.json")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--quiet", action="store_true", help="write the JSON only")
    args = ap.parse_args(argv)

    roles = read_roles(args.har)
    if len(roles) < 2:
        print("warning: one role only - authz gaps need two", file=sys.stderr)
    matrix = analyse(roles)
    found = verdicts(matrix)
    payload = {"matrix": matrix, "candidates": found}
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if not args.quiet:
        print_table(matrix, found, args.limit)
    total = sum(len(v) for v in found.values())
    print(f"\n{len(matrix['endpoints'])} endpoints across {len(roles)} roles; "
          f"{total} candidate(s)")
    print(f"file  {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
