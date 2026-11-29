#!/usr/bin/env python3
"""Rank programs by expected value per hour of hunting.

usage:
    python tools/ev.py programs.json
    python tools/ev.py programs.json --top 10 --markdown engagements/shortlist.md
    python tools/ev.py programs.json --set acme.max_bounty=5000 --set acme.payout_days=21

Input — a JSON array, or {"programs": [...]}, one object per program:

    {
      "name": "acme",
      "platform": "hackerone",
      "max_bounty": 5000,          # top of the published table, 0 for VDP
      "median_bounty": 500,        # what a typical valid report actually pays
      "payout_days": 21,           # median days report -> money
      "resolved_90d": 40,          # reports resolved in the last 90 days
      "reports_total": 1200,       # lifetime resolved reports
      "surface_age": 4,            # 0-5, references/01-program-selection.md
      "scope_size": 30,            # in-scope assets
      "new_assets_90d": 6,         # assets added in the last 90 days
      "vdp": false,
      "notes": "new api subdomain"
    }

Only `name` is required; anything missing is treated as unknown and the score is
reported with the assumptions it made, so a guess never looks like a measurement.

The model is deliberately simple and monotone: it exists to order a shortlist,
not to predict money. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULTS = {
    "platform": "",
    "max_bounty": 0,
    "median_bounty": 0,
    "payout_days": None,
    "resolved_90d": 0,
    "reports_total": 0,
    "surface_age": None,
    "scope_size": 0,
    "new_assets_90d": 0,
    "vdp": False,
    "notes": "",
}


def coerce(value: str):
    low = value.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            continue
    return value


def apply_sets(programs: list[dict], pairs: list[str]) -> None:
    by_name = {str(p.get("name", "")).lower(): p for p in programs}
    for pair in pairs:
        if "=" not in pair or "." not in pair:
            print(f"skip --set {pair}: expected name.field=value", file=sys.stderr)
            continue
        target, _, rest = pair.partition(".")
        field, _, value = rest.partition("=")
        prog = by_name.get(target.lower())
        if prog is None:
            print(f"skip --set {pair}: no program {target}", file=sys.stderr)
            continue
        prog[field] = coerce(value)


def score(prog: dict) -> tuple[float, list[str]]:
    """Return (score, assumptions). Higher is a better place to spend an hour."""
    assumptions: list[str] = []

    median = prog.get("median_bounty") or 0
    top = prog.get("max_bounty") or 0
    if median:
        money = float(median)
    elif top:
        money = float(top) * 0.15  # a typical valid report is nowhere near the ceiling
        assumptions.append("median unknown — estimated as 15% of max")
    else:
        money = 0.0
        if prog.get("vdp"):
            assumptions.append("VDP — no money, reputation only")
        else:
            assumptions.append("no bounty data — treated as unpaid")

    # Speed: how long the money is tied up, and whether the program is alive.
    days = prog.get("payout_days")
    if days is None:
        speed = 0.6
        assumptions.append("payout speed unknown — neutral 0.6")
    else:
        days = float(days)
        if days <= 14:
            speed = 1.0
        elif days <= 30:
            speed = 0.85
        elif days <= 60:
            speed = 0.6
        elif days <= 90:
            speed = 0.35
        else:
            speed = 0.15
            assumptions.append(f"slow payout ({int(days)}d)")

    resolved = prog.get("resolved_90d") or 0
    if resolved >= 60:
        alive = 1.0
    elif resolved >= 20:
        alive = 0.85
    elif resolved >= 5:
        alive = 0.6
    elif resolved > 0:
        alive = 0.35
    else:
        alive = 0.2
        assumptions.append("nothing resolved in 90 days")

    age = prog.get("surface_age")
    if age is None:
        fresh = 0.55
        assumptions.append("surface age unknown — neutral 0.55")
    else:
        fresh = max(0.0, min(1.0, float(age) / 5.0))

    new = prog.get("new_assets_90d") or 0
    new_factor = min(1.0, 0.4 + 0.1 * float(new)) if new else 0.4

    total = prog.get("reports_total") or 0
    size = prog.get("scope_size") or 0
    if total and size:
        per_asset = total / size
        # 40 resolved reports per asset is crowded; 4 is open.
        crowd = max(0.15, min(1.0, 4.0 / max(per_asset, 0.1) / 4.0))
        crowd = max(0.15, min(1.0, 1.0 / (1.0 + per_asset / 60.0)))
    else:
        crowd = 0.6
        assumptions.append("report volume unknown — neutral 0.6")

    value = (money ** 0.6 if money > 0 else 0.0)
    raw = value * speed * alive * (0.35 + 0.65 * fresh) * new_factor * crowd
    return round(raw, 2), assumptions


def markdown(rows: list[dict]) -> str:
    lines = ["# Shortlist by expected value", ""]
    lines += ["| # | Program | Score | Median | Payout days | Surface age | New 90d | Assumptions |"]
    lines += ["|---|---|---|---|---|---|---|---|"]
    for i, row in enumerate(rows, 1):
        p = row["program"]
        lines.append(
            f"| {i} | `{p['name']}` | {row['score']} | "
            f"{p.get('median_bounty') or p.get('max_bounty') or '—'} | "
            f"{p.get('payout_days') if p.get('payout_days') is not None else '—'} | "
            f"{p.get('surface_age') if p.get('surface_age') is not None else '—'} | "
            f"{p.get('new_assets_90d') or 0} | "
            f"{'; '.join(row['assumptions']) or '—'} |"
        )
    lines += ["", "## How to read this", "",
              "Score is an ordering device, not a prediction. A high score with many",
              "assumptions is a program you have not measured yet — fill the numbers in",
              "with `--set` and re-run before committing a day to it.", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Rank programs by expected value per hour.")
    ap.add_argument("programs", help="JSON array of programs")
    ap.add_argument("--top", type=int, default=0, help="only show the top N")
    ap.add_argument("--markdown", help="write a markdown shortlist here")
    ap.add_argument("-o", "--output", help="write scored JSON here")
    ap.add_argument("--set", action="append", default=[], metavar="NAME.FIELD=VALUE",
                    help="override a field, repeatable")
    args = ap.parse_args()

    path = Path(args.programs)
    if not path.exists():
        print(f"no such file: {path}", file=sys.stderr)
        return 1
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        print(f"not JSON: {exc}", file=sys.stderr)
        return 1

    programs = data.get("programs") if isinstance(data, dict) else data
    if not isinstance(programs, list) or not programs:
        print("expected a JSON array of programs", file=sys.stderr)
        return 1

    merged = []
    for item in programs:
        if not isinstance(item, dict) or not item.get("name"):
            print("skip entry without a name", file=sys.stderr)
            continue
        prog = {**DEFAULTS, **item}
        merged.append(prog)

    apply_sets(merged, args.set)

    rows = []
    for prog in merged:
        value, assumptions = score(prog)
        rows.append({"program": prog, "score": value, "assumptions": assumptions})
    rows.sort(key=lambda r: -r["score"])
    if args.top:
        rows = rows[: args.top]

    for i, row in enumerate(rows, 1):
        p = row["program"]
        payout = p.get("payout_days")
        age = p.get("surface_age")
        money = p.get("median_bounty") or p.get("max_bounty") or "—"
        print(f"{i:>2}. {p['name']:<24} score {row['score']:>7}  "
              f"median {str(money):>7}  "
              f"payout {payout if payout is not None else '—':>4}d  "
              f"age {age if age is not None else '—'}/5")
        if row["assumptions"]:
            print(f"    assumptions: {'; '.join(row['assumptions'])}")

    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
        print(f"-> {args.output}")
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(markdown(rows) + "\n", encoding="utf-8")
        print(f"shortlist -> {args.markdown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
