---
description: Keep the engagement as two linked graphs — what exists, and what was tried with what result. Coverage ledger and intent queue.
argument-hint: [init|next|coverage|show] [asset|node ...]
allowed-tools: Bash, Read, Write, WebFetch
---

# /bbw-graph

The engagement's memory. Asset graph answers *what exists*; exploration graph
answers *what was tried, with what result and why*. A finding is only written when
both agree. `references/30-engagement-graph.md`.

**Input:** `$ARGUMENTS` — a subcommand, or nothing to get the queue.

```
/bbw-graph
/bbw-graph init
/bbw-graph coverage
/bbw-graph asset add --kind subdomain --value api.acme.com
/bbw-graph node set 7 --status dead --body "45 min, clean 404 control"
```

---

## Step 0 — The two numbers

```
Acme — surface age 4 — median payout 21 days — queue has 3 open intents, coverage 6/11
```

Surface age 0 with nothing changed → `dead — nothing new in scope`, next target
(`AGENTS.md` §6.1).

## Step 1 — Does the graph exist

```bash
test -f .bbw/graph.db || python tools/graph.py init
python tools/graph.py show
```

`show` prints asset/node/edge/finding counts and the open-intent count. Empty graph
on an engagement that has been running for a day means the work is only in your
head, which is the problem this command exists to fix.

## Step 2 — Load the surface once

From `scope.json` and the live-host list, add the tree in order — roots, then
children. Parents must exist; the tool refuses a dangling parent on purpose.

```bash
python tools/graph.py asset add --kind root_domain --value acme.com
python tools/graph.py asset add --kind subdomain   --value api.acme.com --parent 1
python tools/graph.py asset add --kind endpoint    --value "GET /api/v1/orders/{id}" --parent 2
python tools/graph.py asset list --kind subdomain
```

`(kind, value)` is unique, so this is safe to re-run after every recon pass. New
hosts appear, existing ones do not duplicate.

## Step 3 — Turn the plan into intents

One goal per question, one intent per testable attempt, anchored to the asset.

```bash
python tools/graph.py node add --kind goal   --title "cross-tenant order read" --asset 3
python tools/graph.py node add --kind intent --title "swap id across tenants" --asset 3
python tools/graph.py link 1 2 --rel spawns
```

Class-to-intent map, so intents are uniform:

| Asset looks like | Intent |
|---|---|
| `/orders/{id}`, `/files/{id}`, `/users/{id}` | BOLA: other account's id |
| `/admin/`, role field, permission object | BFLA: same request as lower role |
| search, filter, template, filename | injection: one class, one payload family |
| cart, coupon, refund, credit, invite | logic: one abuse path |
| login, reset, MFA, token | auth: one bypass path |
| new host, new release, new JS | surface: what changed, what is reachable |

## Step 4 — Work the queue

```bash
python tools/graph.py next
```

Open intents first, then untested live assets. Take the top one, work it under its
budget (`references/30-engagement-graph.md`, budget table), then set status **and**
body in one command:

```bash
python tools/graph.py node set 2 --status done --body "200 with invoice 8841 belonging to tenant B"
python tools/graph.py node set 9 --status dead --body "403 for every method; verb tampering breaks rules"
```

A `dead` body is the pivot note. Without it you re-open the same intent next week.

## Step 5 — Anchor the finding

```bash
python tools/graph.py node add --kind finding --title "invoice 8841 readable cross-tenant" --asset 3
python tools/graph.py link 2 4 --rel yields
python tools/graph.py link 4 3 --rel derived_from
python tools/graph.py link 4 1 --rel proves
```

Four lines, and the report's scope chain writes itself: asset, test, fact,
finding. A finding with no `derived_from` is a guess.

## Step 6 — Read the holes

```bash
python tools/graph.py coverage
python tools/graph.py export -o engagements/acme/graph.json
```

Coverage is the only score: assets with a finished intent over assets. Below half
at the two-hour mark means scanning, not hunting.

---

## Output shape

```
graph 11 assets, 19 nodes, 4 findings, 6 open intents
queue intent 7: BOLA on /api/orders/{id}
queue asset 11: subdomain admin.acme.com (untested)
coverage 6/11 assets have a finished intent
file engagements/acme/graph.json
```

## Stop conditions

- `next` empty and coverage complete → add an asset, not another pass on the same one.
- Every open intent is old and untouched → they are dead; mark them and pivot.
- A finding cannot be anchored to an asset → it is not in scope; drop it.
- Coverage flat across three sessions → the intents are too broad; split them.
