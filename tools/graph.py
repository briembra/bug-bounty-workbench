#!/usr/bin/env python3
"""The engagement graph: two linked graphs in one SQLite file.

usage:
    python tools/graph.py init
    python tools/graph.py asset add --kind subdomain --value api.example.com --parent 2
    python tools/graph.py asset list --kind subdomain
    python tools/graph.py asset set 7 --status dead --note "WAF, only bypass breaks rules"
    python tools/graph.py node add --kind intent --title "BOLA on /api/orders/{id}" --asset 7
    python tools/graph.py node set 3 --status done
    python tools/graph.py link 3 4 --rel yields
    python tools/graph.py coverage
    python tools/graph.py next
    python tools/graph.py show
    python tools/graph.py export -o graph.json

Why two graphs. The asset graph answers *what exists*; the exploration graph
answers *what was tried, with what result and why*. A finding is only useful if
both agree: it hangs off an asset and off the intent that proved it. Anchors are
the join, and coverage is the reason the join exists - an asset with no finished
intent is untested, and that is the next thing you work.

Node kinds: goal, intent, fact, finding, hint.
Edge relations: spawns, derived_from, yields, proves.
Status: open, done, dead, blocked.

Standard library only. Default database: .bbw/graph.db
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = ".bbw/graph.db"

KINDS = ("goal", "intent", "fact", "finding", "hint")
ASSET_KINDS = ("root_domain", "subdomain", "ip", "service", "app", "endpoint")
RELS = ("spawns", "derived_from", "yields", "proves")
STATUSES = ("open", "done", "dead", "blocked")

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id       INTEGER PRIMARY KEY,
    kind     TEXT NOT NULL,
    value    TEXT NOT NULL,
    parent   INTEGER REFERENCES assets(id),
    company  TEXT,
    status   TEXT NOT NULL DEFAULT 'live',
    note     TEXT,
    created  TEXT NOT NULL,
    UNIQUE (kind, value)
);
CREATE TABLE IF NOT EXISTS nodes (
    id       INTEGER PRIMARY KEY,
    kind     TEXT NOT NULL,
    title    TEXT NOT NULL,
    body     TEXT,
    status   TEXT NOT NULL DEFAULT 'open',
    task     TEXT,
    created  TEXT NOT NULL,
    updated  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    src  INTEGER NOT NULL REFERENCES nodes(id),
    dst  INTEGER NOT NULL REFERENCES nodes(id),
    rel  TEXT NOT NULL,
    PRIMARY KEY (src, dst, rel)
);
CREATE TABLE IF NOT EXISTS anchors (
    node_id  INTEGER NOT NULL REFERENCES nodes(id),
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    PRIMARY KEY (node_id, asset_id)
);
CREATE INDEX IF NOT EXISTS idx_assets_parent ON assets(parent);
CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind, status);
CREATE INDEX IF NOT EXISTS idx_anchors_asset ON anchors(asset_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def die(msg: str, code: int = 1) -> None:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(code)


def add_asset(con, kind, value, parent, company, note) -> int:
    if kind not in ASSET_KINDS:
        die(f"asset kind must be one of {', '.join(ASSET_KINDS)}")
    if parent is not None and not con.execute("SELECT 1 FROM assets WHERE id=?", (parent,)).fetchone():
        die(f"parent asset {parent} does not exist")
    row = con.execute("SELECT id FROM assets WHERE kind=? AND value=?", (kind, value)).fetchone()
    if row:
        print(f"asset exists: {row['id']} {kind} {value}")
        return int(row["id"])
    cur = con.execute(
        "INSERT INTO assets (kind, value, parent, company, note, created) VALUES (?,?,?,?,?,?)",
        (kind, value, parent, company, note, now()),
    )
    con.commit()
    print(f"asset {cur.lastrowid}: {kind} {value}" + (f" (parent {parent})" if parent else ""))
    return int(cur.lastrowid)


def add_node(con, kind, title, body, status, task, assets) -> int:
    if kind not in KINDS:
        die(f"node kind must be one of {', '.join(KINDS)}")
    if status not in STATUSES:
        die(f"status must be one of {', '.join(STATUSES)}")
    cur = con.execute(
        "INSERT INTO nodes (kind, title, body, status, task, created, updated) VALUES (?,?,?,?,?,?,?)",
        (kind, title, body, status, task, now(), now()),
    )
    nid = int(cur.lastrowid)
    for aid in assets:
        if not con.execute("SELECT 1 FROM assets WHERE id=?", (aid,)).fetchone():
            die(f"asset {aid} does not exist")
        con.execute("INSERT OR IGNORE INTO anchors (node_id, asset_id) VALUES (?,?)", (nid, aid))
    con.commit()
    print(f"node {nid}: {kind} {title!r}" + (f" anchored to {assets}" if assets else ""))
    return nid


def parse_ids(raw: str | None) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            die(f"not an id: {part}")
    return out


def coverage(con) -> int:
    rows = con.execute(
        """
        SELECT a.id, a.kind, a.value, a.status, a.note,
               COUNT(DISTINCT CASE WHEN n.kind='intent' THEN n.id END)        AS intents,
               COUNT(DISTINCT CASE WHEN n.kind='intent' AND n.status='done'
                                    THEN n.id END)                            AS done,
               COUNT(DISTINCT CASE WHEN n.kind='finding' THEN n.id END)       AS findings
        FROM assets a
        LEFT JOIN anchors an ON an.asset_id = a.id
        LEFT JOIN nodes n    ON n.id = an.node_id
        GROUP BY a.id
        ORDER BY a.kind, a.value
        """
    ).fetchall()
    if not rows:
        print("no assets yet - start with: graph.py asset add --kind subdomain --value <host>")
        return 0
    print(f"{'id':>4} {'kind':<12} {'asset':<44} {'intents':>7} {'done':>4} {'fnd':>3}  state")
    tested = 0
    for r in rows:
        state = "dead" if r["status"] == "dead" else ("tested" if r["done"] else "untested")
        tested += 1 if r["done"] else 0
        print(f"{r['id']:>4} {r['kind']:<12} {r['value'][:44]:<44} "
              f"{r['intents']:>7} {r['done']:>4} {r['findings']:>3}  {state}")
    print(f"\n{tested}/{len(rows)} assets have a finished intent")
    return 0


def next_work(con) -> int:
    intents = con.execute(
        "SELECT id, title FROM nodes WHERE kind='intent' AND status='open' ORDER BY id LIMIT 5"
    ).fetchall()
    untested = con.execute(
        """
        SELECT a.id, a.kind, a.value
        FROM assets a
        WHERE a.status='live' AND NOT EXISTS (
            SELECT 1 FROM anchors an JOIN nodes n ON n.id=an.node_id
            WHERE an.asset_id=a.id AND n.kind='intent' AND n.status IN ('done','dead')
        )
        ORDER BY a.id LIMIT 5
        """
    ).fetchall()
    if not intents and not untested:
        print("nothing queued and every live asset has a finished intent - pick a new asset")
        return 0
    if intents:
        print("open intents:")
        for r in intents:
            print(f"  intent {r['id']}: {r['title']}")
    if untested:
        print("untested live assets:")
        for r in untested:
            print(f"  asset {r['id']}: {r['kind']} {r['value']}")
    return 0


def show(con) -> int:
    counts = {
        "assets": con.execute("SELECT COUNT(*) c FROM assets").fetchone()["c"],
        "nodes": con.execute("SELECT COUNT(*) c FROM nodes").fetchone()["c"],
        "edges": con.execute("SELECT COUNT(*) c FROM edges").fetchone()["c"],
        "findings": con.execute("SELECT COUNT(*) c FROM nodes WHERE kind='finding'").fetchone()["c"],
        "open_intents": con.execute(
            "SELECT COUNT(*) c FROM nodes WHERE kind='intent' AND status='open'").fetchone()["c"],
    }
    print("engagement graph")
    for k, v in counts.items():
        print(f"  {k:<13} {v}")
    for r in con.execute("SELECT kind, status, COUNT(*) c FROM nodes GROUP BY kind, status"):
        print(f"  {r['kind']:<9} {r['status']:<8} {r['c']}")
    return 0


def export(con, path: str) -> int:
    data = {
        "assets": [dict(r) for r in con.execute("SELECT * FROM assets ORDER BY id")],
        "nodes": [dict(r) for r in con.execute("SELECT * FROM nodes ORDER BY id")],
        "edges": [dict(r) for r in con.execute("SELECT * FROM edges")],
        "anchors": [dict(r) for r in con.execute("SELECT * FROM anchors")],
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"wrote {path} ({len(data['assets'])} assets, {len(data['nodes'])} nodes)")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Two linked graphs: what exists and what was tried")
    ap.add_argument("--db", default=DEFAULT_DB, help=f"database path (default {DEFAULT_DB})")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database")

    p_asset = sub.add_parser("asset", help="asset graph operations")
    a_sub = p_asset.add_subparsers(dest="asset_cmd", required=True)
    a_add = a_sub.add_parser("add")
    a_add.add_argument("--kind", required=True)
    a_add.add_argument("--value", required=True)
    a_add.add_argument("--parent", type=int)
    a_add.add_argument("--company")
    a_add.add_argument("--note")
    a_list = a_sub.add_parser("list")
    a_list.add_argument("--kind")
    a_list.add_argument("--status", default="live")
    a_set = a_sub.add_parser("set")
    a_set.add_argument("id", type=int)
    a_set.add_argument("--status", choices=("live", "dead"))
    a_set.add_argument("--note")

    p_node = sub.add_parser("node", help="exploration graph operations")
    n_sub = p_node.add_subparsers(dest="node_cmd", required=True)
    n_add = n_sub.add_parser("add")
    n_add.add_argument("--kind", required=True)
    n_add.add_argument("--title", required=True)
    n_add.add_argument("--body")
    n_add.add_argument("--status", default="open")
    n_add.add_argument("--task")
    n_add.add_argument("--asset", help="comma separated asset ids to anchor")
    n_list = n_sub.add_parser("list")
    n_list.add_argument("--kind")
    n_list.add_argument("--status")
    n_set = n_sub.add_parser("set")
    n_set.add_argument("id", type=int)
    n_set.add_argument("--status", choices=STATUSES)
    n_set.add_argument("--body")

    p_link = sub.add_parser("link", help="edge between two nodes")
    p_link.add_argument("src", type=int)
    p_link.add_argument("dst", type=int)
    p_link.add_argument("--rel", required=True, choices=RELS)

    sub.add_parser("coverage", help="per-asset tested/untested ledger")
    sub.add_parser("next", help="what to work on now")
    sub.add_parser("show", help="counts")
    p_exp = sub.add_parser("export", help="dump the graph to JSON")
    p_exp.add_argument("-o", "--output", required=True)

    args = ap.parse_args(argv)
    con = connect(args.db)

    if args.cmd == "init":
        print(f"ready: {args.db}")
        return 0
    if args.cmd == "asset":
        if args.asset_cmd == "add":
            add_asset(con, args.kind, args.value, args.parent, args.company, args.note)
            return 0
        if args.asset_cmd == "list":
            q = "SELECT * FROM assets WHERE 1=1"
            params: list = []
            if args.kind:
                q += " AND kind=?"
                params.append(args.kind)
            if args.status:
                q += " AND status=?"
                params.append(args.status)
            rows = con.execute(q + " ORDER BY kind, value", params).fetchall()
            if not rows:
                print("no assets match")
                return 0
            for r in rows:
                parent = f" parent={r['parent']}" if r["parent"] else ""
                note = f"  # {r['note']}" if r["note"] else ""
                print(f"{r['id']:>4} {r['kind']:<12} {r['value']}{parent}{note}")
            return 0
        if args.asset_cmd == "set":
            if not con.execute("SELECT 1 FROM assets WHERE id=?", (args.id,)).fetchone():
                die(f"asset {args.id} does not exist")
            if args.status:
                con.execute("UPDATE assets SET status=? WHERE id=?", (args.status, args.id))
            if args.note:
                con.execute("UPDATE assets SET note=? WHERE id=?", (args.note, args.id))
            con.commit()
            print(f"asset {args.id} updated")
            return 0
    if args.cmd == "node":
        if args.node_cmd == "add":
            add_node(con, args.kind, args.title, args.body, args.status, args.task,
                     parse_ids(args.asset))
            return 0
        if args.node_cmd == "list":
            q = "SELECT * FROM nodes WHERE 1=1"
            params: list = []
            if args.kind:
                q += " AND kind=?"
                params.append(args.kind)
            if args.status:
                q += " AND status=?"
                params.append(args.status)
            rows = con.execute(q + " ORDER BY id", params).fetchall()
            if not rows:
                print("no nodes match")
                return 0
            for r in rows:
                print(f"{r['id']:>4} {r['kind']:<8} {r['status']:<8} {r['title']}")
            return 0
        if args.node_cmd == "set":
            if not con.execute("SELECT 1 FROM nodes WHERE id=?", (args.id,)).fetchone():
                die(f"node {args.id} does not exist")
            if args.status:
                con.execute("UPDATE nodes SET status=? WHERE id=?", (args.status, args.id))
            if args.body is not None:
                con.execute("UPDATE nodes SET body=? WHERE id=?", (args.body, args.id))
            con.execute("UPDATE nodes SET updated=? WHERE id=?", (now(), args.id))
            con.commit()
            print(f"node {args.id} updated")
            return 0
    if args.cmd == "link":
        for nid in (args.src, args.dst):
            if not con.execute("SELECT 1 FROM nodes WHERE id=?", (nid,)).fetchone():
                die(f"node {nid} does not exist")
        if args.src == args.dst:
            die("a node cannot link to itself")
        con.execute("INSERT OR IGNORE INTO edges (src, dst, rel) VALUES (?,?,?)",
                    (args.src, args.dst, args.rel))
        con.commit()
        print(f"edge {args.src} -{args.rel}-> {args.dst}")
        return 0
    if args.cmd == "coverage":
        return coverage(con)
    if args.cmd == "next":
        return next_work(con)
    if args.cmd == "show":
        return show(con)
    if args.cmd == "export":
        return export(con, args.output)
    die("unknown command")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
