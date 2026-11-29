#!/usr/bin/env python3
"""Turn a browser HAR or Burp XML export into an endpoint inventory.

usage:
    python tools/har.py capture.har -o engagements/acme/inventory.json
    python tools/har.py burp-export.xml --markdown engagements/acme/map.md

Why this exists: the fastest way to map an authenticated app is to use it
normally and export the traffic. Browsing is the recon. This reads that export
and produces the thing the rest of the method needs — hosts, endpoints, params,
body fields, which ones carry auth, and which ones look like object ids.

Reads HAR (Chrome, Firefox, Edge, Safari, Insomnia) and Burp Suite XML exports.
Standard library only. Never touches the network.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

# Params that take an object reference. These are the authz test surface: swap
# the value for one belonging to another account and see whether it is checked.
ID_PARAMS = {
    "id", "uid", "user", "userid", "user_id", "account", "accountid",
    "account_id", "customer", "customer_id", "member", "member_id", "org",
    "org_id", "organization", "organization_id", "tenant", "tenant_id",
    "team", "team_id", "project", "project_id", "workspace", "workspace_id",
    "order", "order_id", "invoice", "invoice_id", "payment", "payment_id",
    "transaction", "transaction_id", "subscription", "subscription_id",
    "file", "file_id", "document", "document_id", "doc", "doc_id",
    "attachment", "attachment_id", "ticket", "ticket_id", "case", "case_id",
    "thread", "thread_id", "message", "message_id", "comment", "comment_id",
    "post", "post_id", "item", "item_id", "product", "product_id",
    "booking", "booking_id", "reservation", "reservation_id", "cart",
    "cart_id", "session", "session_id", "key", "token_id", "role", "role_id",
    "group", "group_id", "parent", "parent_id", "owner", "owner_id",
    "uuid", "guid", "ref", "ref_id", "pid", "cid", "sid",
}

# Params that are sinks for a server-side fetch, a redirect, or a file read.
FETCH_PARAMS = {
    "url", "uri", "link", "href", "src", "dest", "destination", "target",
    "redirect", "redirect_uri", "redirect_url", "return", "returnurl",
    "return_url", "next", "continue", "callback", "callback_url", "webhook",
    "image", "image_url", "avatar", "avatar_url", "file", "filename", "path",
    "filepath", "dir", "folder", "template", "theme", "lang", "locale",
    "host", "domain", "site", "feed", "proxy", "source", "origin",
}

# Params that reach a query, a sort, a filter, or a template.
INJECT_PARAMS = {
    "q", "query", "search", "s", "term", "keyword", "filter", "sort", "order",
    "orderby", "order_by", "dir", "limit", "offset", "page", "start", "count",
    "fields", "select", "where", "expand", "include", "exclude", "format",
    "type", "view", "mode", "name", "title", "email", "username", "text",
    "message", "comment", "description", "html", "template", "render",
}

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
HEX_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
NUM_RE = re.compile(r"^\d+$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")

AUTH_HEADERS = ("authorization", "cookie", "x-api-key", "x-auth-token", "x-csrf-token", "x-xsrf-token")


def norm_segment(seg: str) -> str:
    """Collapse a value that looks like an identifier so paths group together."""
    if not seg:
        return seg
    if UUID_RE.match(seg):
        return "{uuid}"
    if HEX_RE.match(seg):
        return "{hex}"
    if NUM_RE.match(seg):
        return "{id}"
    if SLUG_RE.match(seg) and any(ch.isdigit() for ch in seg):
        return "{slug}"
    return seg


def norm_path(path: str) -> str:
    return "/".join(norm_segment(seg) for seg in path.split("/"))


def classify(name: str) -> list[str]:
    key = name.lower()
    tags = []
    if key in ID_PARAMS or key.endswith("_id") or key.endswith("id") and len(key) > 2:
        tags.append("authz")
    if key in FETCH_PARAMS:
        tags.append("fetch")
    if key in INJECT_PARAMS:
        tags.append("inject")
    return tags


def json_keys(text: str, depth: int = 0) -> list[str]:
    """Top-level-ish keys from a JSON body, bounded so a huge blob cannot hang."""
    if depth > 3 or not text or len(text) > 2_000_000:
        return []
    try:
        value = json.loads(text)
    except Exception:
        return []
    keys: list[str] = []

    def walk(node, level):
        if level > 3:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                if isinstance(key, str):
                    keys.append(key)
                walk(child, level + 1)
        elif isinstance(node, list):
            for child in node[:5]:
                walk(child, level + 1)

    walk(value, depth)
    return keys[:200]


def form_keys(text: str) -> list[str]:
    if not text:
        return []
    return [k for k, _ in parse_qsl(text, keep_blank_values=True)][:200]


def parse_har(data: dict) -> list[dict]:
    requests = []
    for entry in data.get("log", {}).get("entries", []):
        req = entry.get("request", {})
        res = entry.get("response", {})
        url = req.get("url", "")
        if not url:
            continue
        headers = {h.get("name", "").lower(): h.get("value", "") for h in req.get("headers", [])}
        post = req.get("postData") or {}
        mime = post.get("mimeType", "")
        text = post.get("text", "")
        body_keys = json_keys(text) if "json" in mime else form_keys(text)
        requests.append({
            "method": req.get("method", "GET").upper(),
            "url": url,
            "headers": headers,
            "body_keys": body_keys,
            "status": res.get("status"),
            "mime": (res.get("content") or {}).get("mimeType", ""),
            "size": (res.get("content") or {}).get("size", 0),
        })
    return requests


def parse_burp_xml(text: str) -> list[dict]:
    """Burp XML is flat enough for a tolerant regex pass; no XML parser games."""
    requests = []
    for block in re.findall(r"<item>(.*?)</item>", text, re.S):
        req_match = re.search(r"<request base64=\"(\w+)\">(.*?)</request>", block, re.S)
        status_match = re.search(r"<status>(\d+)</status>", block)
        mime_match = re.search(r"<mimetype>(.*?)</mimetype>", block)
        if not req_match:
            continue
        raw = req_match.group(2)
        if req_match.group(1) == "true":
            try:
                raw = base64.b64decode(raw).decode("utf-8", "replace")
            except Exception:
                continue
        head, _, body = raw.partition("\r\n\r\n")
        lines = head.splitlines()
        if not lines:
            continue
        parts = lines[0].split()
        if len(parts) < 2:
            continue
        method, target = parts[0].upper(), parts[1]
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                name, _, value = line.partition(":")
                headers[name.strip().lower()] = value.strip()
        host = headers.get("host", "")
        url = target if target.startswith("http") else f"https://{host}{target}"
        ctype = headers.get("content-type", "")
        body_keys = json_keys(body) if "json" in ctype else form_keys(body)
        requests.append({
            "method": method,
            "url": url,
            "headers": headers,
            "body_keys": body_keys,
            "status": int(status_match.group(1)) if status_match else None,
            "mime": mime_match.group(1) if mime_match else "",
            "size": len(body),
        })
    return requests


def build(requests: list[dict]) -> dict:
    hosts = defaultdict(lambda: {"requests": 0, "statuses": defaultdict(int), "mimes": defaultdict(int)})
    endpoints = {}
    params = defaultdict(lambda: {"authz": set(), "fetch": set(), "inject": set()})
    authz_endpoints: set[str] = set()

    for req in requests:
        parts = urlsplit(req["url"])
        host = parts.hostname or ""
        path = norm_path(parts.path or "/")
        key = f"{req['method']} {host}{path}"

        entry = endpoints.get(key)
        if entry is None:
            entry = endpoints[key] = {
                "method": req["method"],
                "host": host,
                "path": path,
                "params": set(),
                "body": set(),
                "statuses": set(),
                "auth": False,
                "mime": req.get("mime", ""),
                "hits": 0,
                "tags": set(),
            }

        entry["hits"] += 1
        if req.get("status") is not None:
            entry["statuses"].add(req["status"])
        if req.get("mime"):
            entry["mime"] = req["mime"]
        if any(name in req["headers"] for name in AUTH_HEADERS):
            entry["auth"] = True

        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        for name in query:
            entry["params"].add(name)
            for tag in classify(name):
                params[name][tag].add(key)
        for name in req.get("body_keys", []):
            entry["body"].add(name)
            for tag in classify(name):
                params[name][tag].add(key)

        # A path segment that normalised to an identifier is an object reference.
        if "{" in path:
            entry["tags"].add("object-path")
            authz_endpoints.add(key)

        h = hosts[host]
        h["requests"] += 1
        if req.get("status") is not None:
            h["statuses"][str(req["status"])] += 1
        if req.get("mime"):
            h["mimes"][req["mime"].split(";")[0]] += 1

    out_endpoints = []
    for key in sorted(endpoints):
        entry = endpoints[key]
        entry["params"] = sorted(entry["params"])
        entry["body"] = sorted(entry["body"])
        entry["statuses"] = sorted(entry["statuses"])
        entry["tags"] = sorted(entry["tags"])
        if entry["params"] or entry["body"]:
            if any(classify(name) for name in entry["params"] + entry["body"]):
                entry["tags"].append("takes-input")
        if entry["method"] in ("POST", "PUT", "PATCH", "DELETE"):
            entry["tags"].append("write")
        out_endpoints.append(entry)

    return {
        "hosts": {
            host: {
                "requests": h["requests"],
                "statuses": dict(h["statuses"]),
                "mimes": dict(h["mimes"]),
            }
            for host, h in sorted(hosts.items())
        },
        "endpoints": out_endpoints,
        "params": {
            name: {tag: sorted(keys) for tag, keys in tags.items() if keys}
            for name, tags in sorted(params.items())
        },
        "authz_endpoints": sorted(authz_endpoints),
    }


def markdown(inv: dict) -> str:
    lines = ["# Surface map (from captured traffic)", ""]
    lines.append("## Hosts")
    lines.append("")
    lines.append("| Host | Requests | Statuses | Types |")
    lines.append("|---|---|---|---|")
    for host, info in inv["hosts"].items():
        statuses = ", ".join(f"{k}x{v}" for k, v in info["statuses"].items())
        types = ", ".join(list(info["mimes"])[:4])
        lines.append(f"| `{host}` | {info['requests']} | {statuses} | {types} |")

    lines += ["", "## Endpoints", "", "| Method | Path | Params | Body | Tags |", "|---|---|---|---|---|"]
    for entry in inv["endpoints"]:
        params = ", ".join(entry["params"][:6])
        body = ", ".join(entry["body"][:6])
        tags = ", ".join(entry["tags"])
        lines.append(f"| {entry['method']} | `{entry['path']}` | {params} | {body} | {tags} |")

    authz_params = sorted({key for name, tags in inv["params"].items() for key in tags.get("authz", [])})
    object_paths = inv.get("authz_endpoints", [])
    if object_paths or authz_params:
        lines += ["", "## Authorization test surface", ""]
        for key in object_paths[:60]:
            lines.append(f"- `{key}` — object in path")
        for key in authz_params[:60]:
            if key in object_paths:
                continue
            lines.append(f"- `{key}` — object in param")
        lines += ["", "Swap each for a value belonging to the second account. A `200` with the "
                      "victim's data is the bug; a `404`/`403` is the control working."]

    lines += ["", "## Next", "", "- `/bbw-idor` against the object paths above.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="HAR or Burp XML -> endpoint inventory.")
    ap.add_argument("capture", help=".har or Burp .xml export")
    ap.add_argument("-o", "--output", help="write JSON inventory here")
    ap.add_argument("--markdown", help="write a markdown surface map here")
    args = ap.parse_args()

    path = Path(args.capture)
    if not path.exists():
        print(f"no such file: {path}", file=sys.stderr)
        return 1

    text = path.read_text(encoding="utf-8", errors="replace")
    if text.lstrip().startswith("{"):
        try:
            requests = parse_har(json.loads(text))
        except json.JSONDecodeError as exc:
            print(f"not valid HAR JSON: {exc}", file=sys.stderr)
            return 1
    else:
        requests = parse_burp_xml(text)

    if not requests:
        print("no requests found — is this a HAR or Burp XML export?", file=sys.stderr)
        return 1

    inv = build(requests)
    payload = json.dumps(inv, indent=2)

    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
        print(f"{len(inv['endpoints'])} endpoints, {len(inv['hosts'])} hosts -> {args.output}")
    else:
        print(payload)

    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(markdown(inv), encoding="utf-8")
        print(f"map -> {args.markdown}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
