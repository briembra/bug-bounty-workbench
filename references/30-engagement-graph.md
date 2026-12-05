# 30 - The engagement graph

Most hunters keep state in their head, in a scratchpad, or in a folder of notes
they stop reading by day three. Then they re-test the same endpoint twice, forget
which host they already killed, and cannot say why a finding exists or which asset
justifies it. The work is fine; the memory is not.

`tools/graph.py` is that memory. One SQLite file, two linked graphs:

| Graph | Question it answers | Holds |
|---|---|---|
| **Asset** | What exists? | root domains, subdomains, ips, services, apps, endpoints |
| **Exploration** | What was tried, with what result and why? | goals, intents, facts, findings, hints |

A finding is only worth writing if **both** agree on it: it hangs off an asset
(so it is in scope) and off an intent (so you can say what you tested and what
happened). That join is called an **anchor**, and it is the only thing that makes a
finding reproducible a month later.

Everything below is the reason the join exists.

---

## Why two graphs and not a notes file

A notes file records what you *want* to remember. A graph records what you
**must not forget**, because the tools refuse to work without it:

- `graph.py coverage` will not call an asset tested until an intent anchored to it
  is `done` or `dead`.
- `graph.py next` ranks untested live assets above everything else, so the thing
  you skipped is the thing it hands back.
- A finding anchored to an asset that does not exist cannot be created.

That is the whole design: state that is optional is state you lose.

---

## Setup

```bash
python tools/graph.py init
```

Creates `.bbw/graph.db` (schema is created on first use, so any command works).
Override with `--db path/to/graph.db`. Add `.bbw/` to `.gitignore`; it is
engagement state, not source.

---

## The asset graph

Kinds: `root_domain`, `subdomain`, `ip`, `service`, `app`, `endpoint`.

```bash
python tools/graph.py asset add --kind root_domain --value example.com
python tools/graph.py asset add --kind subdomain   --value api.example.com --parent 1
python tools/graph.py asset add --kind endpoint    --value "GET /api/v1/orders/{id}" --parent 2
python tools/graph.py asset list --kind subdomain
python tools/graph.py asset set 2 --status dead --note "WAF drops off-path payloads; bypass breaks rules"
```

- `--parent` builds the tree. A parent that does not exist is an error, not a
  silent null — that is deliberate, a mistyped parent corrupts coverage.
- `--status` is `live` or `dead`. Dead assets stay in the graph: the reason you
  killed them is the most valuable thing in it.
- `(kind, value)` is unique. Re-adding the same asset prints the existing id
  instead of duplicating it, so a recon script can re-run safely.
- `--note` is for the one sentence you would otherwise forget. `dead` without a
  reason is a note to re-test, not a decision.

Scope import: run `tools/scope.py` first, then add roots and wildcard members as
they resolve. The graph is not the scope check — `tools/gate.py` is. The graph is
what you found *inside* scope.

---

## The exploration graph

Kinds:

| Kind | Means | Example |
|---|---|---|
| `goal` | the question for this asset | "can user A read user B's order?" |
| `intent` | one testable attempt | "BOLA: GET /orders/{id} with B's id" |
| `fact` | something learned that is not a finding | "ids are sequential; 404 for missing" |
| `finding` | a candidate worth proving | "order 1002 readable by tenant B" |
| `hint` | a pointer not yet worth an intent | "docs mention ?as_user= for support" |

Statuses: `open`, `done`, `dead`, `blocked`.

```bash
python tools/graph.py node add --kind goal   --title "cross-tenant order read" --asset 3
python tools/graph.py node add --kind intent --title "GET /orders/{id} with another tenant's id" --asset 3 --task "acme"
python tools/graph.py node add --kind finding --title "order 1002 readable cross-tenant" --asset 3
python tools/graph.py node set 1 --status done --body "404 on missing id, 200 on B's id"
python tools/graph.py link 1 2 --rel spawns
```

Edges (`spawns`, `derived_from`, `yields`, `proves`) are what turn a pile of nodes
into an argument:

- `goal --spawns--> intent` — this question produced this attempt.
- `intent --yields--> finding` — this attempt produced this candidate.
- `finding --derived_from--> fact` — this candidate rests on this observed fact.
- `finding --proves--> goal` — this candidate answers the original question.

A `finding` with no `derived_from` is a guess. Write the edge before the report.

---

## The coverage ledger

```bash
$ python tools/graph.py coverage
  id kind         asset                                        intents done fnd  state
   1 root_domain  example.com                                        2    2   0  tested
   2 subdomain    api.example.com                                    3    1   1  untested
   3 endpoint     GET /api/v1/orders/{id}                           1    1   1  tested
   4 subdomain    admin.example.com                                  0    0   0  untested

2/4 assets have a finished intent
```

Rules the ledger enforces:

1. **Finished means `done` or `dead`.** An intent you abandoned without a verdict
   stays `open` and keeps the asset untested. That is correct — you did not finish
   it.
2. **`dead` assets are exempt** from "untested" because the reason is recorded.
3. **One finding does not cover an asset.** A subdomain with a XSS finding still
   has untested auth, rate limits and IDOR until those intents exist.
4. **`blocked` is not finished.** Record why in `--note` and revisit; a blocked
   intent that never moves is a dead end you have not admitted yet.

The last line is the only score that matters: *assets with a finished intent over
assets*. If it is below half at the two-hour mark, you are scanning, not hunting.

---

## The intent queue

```bash
$ python tools/graph.py next
open intents:
  intent 7: BOLA on /api/orders/{id}
  intent 9: role escalation via PATCH /users/me
untested live assets:
  asset 4: subdomain admin.example.com
```

Order is deliberate: open intents first (work you started), then untested live
assets (the coverage hole). When both are empty the tool says so, and that is the
signal to add an asset, not to re-run recon on the same one.

---

## Budget and kill-pivot

Every intent gets a budget before it starts. Written down, not felt.

| Intent class | Time box | Pivot when |
|---|---|---|
| Object-level authz (BOLA) | 45 min | one clean negative (404 control) and no 200 |
| Function-level authz (BFLA) | 30 min | the admin route 403s for every method and verb |
| Injection | 60 min | payloads reflect/encode and no timing delta |
| Business logic | 90 min | the flow has no money, credits or limits |
| Session/auth | 45 min | token is opaque, rotated, bound, and expiring |
| Recon / surface | 30 min | no new asset after one sweep |

When the box expires: **mark the intent**, do not silently drop it.

```bash
python tools/graph.py node set 7 --status dead --body "45 min, clean 404 control, no oracle - killed"
```

That single line is what stops you re-opening the same dead intent next week. The
`dead` body is the pivot note: what would have to change for this to be worth
another look (new release, new role, new endpoint).

Kill-pivot is not giving up. It is spending the remaining hour on an asset where
the ledger says nothing has been tried.

---

## Steering: what to work on next

```bash
python tools/graph.py show          # counts by kind and status
python tools/graph.py next          # the queue
python tools/graph.py coverage      # the holes
python tools/graph.py export -o graph.json   # hand to a report or another tool
```

`export` gives a stable JSON shape (`assets`, `nodes`, `edges`, `anchors`) so the
graph can feed `tools/report_lint.py` checks or a report appendix without anyone
parsing SQLite.

The steering loop, once per session:

1. `next` — take the top intent.
2. Work it under its budget.
3. Set the status **and** the body in the same command.
4. Anchor the finding if there is one: `node add --kind finding --asset <id>`.
5. `coverage` — if the hole got wider, add the intent that fills it.

Anything you cannot express as an intent is a `hint`. Hints are cheap; that is the
point. Promote a hint when the budget exists to test it.

---

## Worked example

```bash
python tools/graph.py init
python tools/graph.py asset add --kind root_domain --value acme.com              # 1
python tools/graph.py asset add --kind subdomain   --value api.acme.com --parent 1  # 2
python tools/graph.py asset add --kind endpoint    --value "GET /api/v2/invoices/{id}" --parent 2  # 3

python tools/graph.py node add --kind goal --title "cross-tenant invoice read" --asset 3   # 1
python tools/graph.py node add --kind intent --title "swap id across tenants" --asset 3   # 2
python tools/graph.py node add --kind fact --title "missing id returns 404, ids sequential"  # 3
python tools/graph.py link 1 2 --rel spawns
python tools/graph.py link 2 3 --rel yields

# tested: 200 on the other tenant's invoice
python tools/graph.py node set 2 --status done --body "200 with invoice 8841 belonging to tenant B"
python tools/graph.py node add --kind finding --title "invoice 8841 readable cross-tenant" --asset 3  # 4
python tools/graph.py link 2 4 --rel yields
python tools/graph.py link 4 3 --rel derived_from
python tools/graph.py link 4 1 --rel proves

python tools/graph.py coverage      # endpoint 3 now tested, 1 finding
```

Note what the report gets for free: the asset chain that proves scope, the intent
that shows the test, the fact that justifies the comparison, and the finding that
answers the goal. No reconstruction from memory.

---

## Failure modes

| Symptom | Cause | Fix |
|---|---|---|
| `parent asset N does not exist` | adding children before the root | add the root first; the IDs print |
| coverage stuck at 0% | intents never set `done` | set status **and** body at the same moment |
| same host re-tested every session | killed assets not recorded | `asset set --status dead --note "<reason>"` |
| finding cannot be reproduced | not anchored to an asset | re-anchor, or drop the finding |
| graph full of hints, no intents | hints used as a to-do list | promote one hint per session, or delete it |
| `.bbw/graph.db` in a commit | not ignored | add `.bbw/` to `.gitignore` |

---

## What the graph is not

- Not the scope check. `tools/gate.py` decides what may be touched; the graph only
  records what was found.
- Not the evidence. Captures live in `findings/<slug>/` via `tools/send.py`
  (`references/31-governed-requests.md`).
- Not a report. It is the index the report is built from — `references/21-report-writing.md`.
- Not a substitute for the two numbers. It tells you what you tried, not whether
  the program is worth another hour (`references/01-program-selection.md`).
