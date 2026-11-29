#!/usr/bin/env python3
"""Read an OpenAPI/Swagger spec and rank its endpoints by test value.

usage:
    python tools/openapi.py openapi.json -o engagements/acme/api.json
    python tools/openapi.py swagger.json --markdown engagements/acme/api.md
    python tools/openapi.py openapi.json --public-only

The spec tells you what the API thinks it does. The interesting part is the gap
between that and what it checks: endpoints that take an object id, endpoints that
are explicitly public, write methods, and anything the spec marks deprecated but
the server still serves.

JSON only. YAML specs are usually one `npx swagger-cli bundle` or an editor
"export as JSON" away, and a half-parser here would be worse than none.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

WRITE = {"post", "put", "patch", "delete"}
ID_RE = re.compile(r"id$|_id$|^id$|uuid|guid|key$|ref$", re.I)


def deref(spec: dict, node):
    if isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return {}
        target = spec
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and part in target:
                target = target[part]
            else:
                return {}
        return target
    return node


def params_of(spec: dict, operation: dict, path_item: dict) -> list[dict]:
    raw = []
    for source in (path_item.get("parameters", []), operation.get("parameters", [])):
        for param in source:
            raw.append(deref(spec, param))
    out = []
    for param in raw:
        if not isinstance(param, dict):
            continue
        schema = param.get("schema") or {}
        out.append({
            "name": param.get("name", ""),
            "in": param.get("in", ""),
            "required": bool(param.get("required")),
            "type": schema.get("type") or param.get("type", ""),
        })
    return out


def request_body_fields(spec: dict, operation: dict) -> list[str]:
    body = deref(spec, operation.get("requestBody") or {})
    content = (body or {}).get("content") or {}
    fields: list[str] = []
    for mime, entry in content.items():
        if "json" not in mime:
            continue
        schema = deref(spec, entry.get("schema") or {})
        for name in (schema.get("properties") or {}):
            fields.append(name)
        break
    # Swagger 2 keeps the body schema in a parameter.
    for param in operation.get("parameters", []):
        param = deref(spec, param)
        if isinstance(param, dict) and param.get("in") == "body":
            schema = deref(spec, param.get("schema") or {})
            fields.extend((schema.get("properties") or {}).keys())
    return sorted(set(fields))[:80]


def security_of(spec: dict, operation: dict) -> list[str]:
    """Return the scheme names that apply. Empty list means anonymous."""
    declared = operation.get("security")
    if declared is None:
        declared = spec.get("security")
    if declared == []:
        return []
    names = []
    for requirement in declared or []:
        if isinstance(requirement, dict):
            names.extend(requirement.keys())
    return sorted(set(names))


def base_url(spec: dict) -> str:
    servers = spec.get("servers") or []
    if servers and isinstance(servers[0], dict):
        return servers[0].get("url", "")
    host = spec.get("host", "")
    base = spec.get("basePath", "")
    if host:
        scheme = (spec.get("schemes") or ["https"])[0]
        return f"{scheme}://{host}{base}"
    return base


def collect(spec: dict) -> list[dict]:
    paths = spec.get("paths") or {}
    rows = []
    for path, item in paths.items():
        item = deref(spec, item)
        if not isinstance(item, dict):
            continue
        for method, operation in item.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            if not isinstance(operation, dict):
                continue
            params = params_of(spec, operation, item)
            path_params = [p["name"] for p in params if p["in"] == "path"]
            query_params = [p["name"] for p in params if p["in"] == "query"]
            security = security_of(spec, operation)
            object_refs = [name for name in path_params + query_params if ID_RE.search(name)]
            body = request_body_fields(spec, operation)

            reasons = []
            if object_refs and not security:
                reasons.append("object id with no declared auth")
            elif object_refs:
                reasons.append("object id — swap for another account's")
            if not security:
                reasons.append("declared public")
            if method.lower() in WRITE:
                reasons.append("write method")
            if operation.get("deprecated"):
                reasons.append("deprecated but still routed")
            for name in body:
                if ID_RE.search(name):
                    reasons.append(f"body takes object ref `{name}`")
                    break

            score = 0
            if object_refs and not security:
                score += 5
            elif object_refs:
                score += 4
            if not security:
                score += 2
            if method.lower() in WRITE:
                score += 2
            if operation.get("deprecated"):
                score += 1
            if any(ID_RE.search(name) for name in body):
                score += 2

            rows.append({
                "method": method.upper(),
                "path": path,
                "operationId": operation.get("operationId", ""),
                "summary": operation.get("summary", ""),
                "auth": security,
                "path_params": path_params,
                "query_params": query_params,
                "body_fields": body,
                "object_refs": object_refs,
                "deprecated": bool(operation.get("deprecated")),
                "score": score,
                "why": reasons,
            })
    rows.sort(key=lambda row: (-row["score"], row["path"], row["method"]))
    return rows


def markdown(spec: dict, rows: list[dict]) -> str:
    title = (spec.get("info") or {}).get("title", "API")
    version = (spec.get("info") or {}).get("version", "")
    lines = [f"# {title} {version} — endpoint ranking", "", f"Base: `{base_url(spec) or 'unknown'}`", ""]
    lines += ["| Score | Method | Path | Auth | Why |", "|---|---|---|---|---|"]
    for row in rows[:120]:
        auth = ", ".join(row["auth"]) if row["auth"] else "**none**"
        why = "; ".join(row["why"]) or "—"
        lines.append(f"| {row['score']} | {row['method']} | `{row['path']}` | {auth} | {why} |")
    public = [row for row in rows if not row["auth"]]
    if public:
        lines += ["", "## Declared public", ""]
        for row in public[:40]:
            lines.append(f"- `{row['method']} {row['path']}`")
    lines += ["", "## Next", "", "- `/bbw-idor` on the object-id rows, two accounts.", "- `/bbw-auth` on anything declared public.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Rank OpenAPI/Swagger endpoints by test value.")
    ap.add_argument("spec", help="OpenAPI or Swagger JSON")
    ap.add_argument("-o", "--output", help="write JSON here")
    ap.add_argument("--markdown", help="write a markdown table here")
    ap.add_argument("--public-only", action="store_true", help="only endpoints with no declared auth")
    ap.add_argument("--min-score", type=int, default=0, help="drop rows below this score")
    args = ap.parse_args()

    path = Path(args.spec)
    if not path.exists():
        print(f"no such file: {path}", file=sys.stderr)
        return 1
    try:
        spec = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        print(f"not JSON: {exc}", file=sys.stderr)
        print("YAML spec? convert it to JSON first, then run again.", file=sys.stderr)
        return 1

    rows = collect(spec)
    if args.public_only:
        rows = [row for row in rows if not row["auth"]]
    rows = [row for row in rows if row["score"] >= args.min_score]

    if not rows:
        print("no endpoints matched", file=sys.stderr)
        return 1

    payload = json.dumps({"base": base_url(spec), "endpoints": rows}, indent=2)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
        print(f"{len(rows)} endpoints -> {args.output}")
    else:
        print(payload)

    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(markdown(spec, rows), encoding="utf-8")
        print(f"table -> {args.markdown}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
