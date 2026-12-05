---
description: Re-run a captured finding and record what happened this time — still reproducible, fixed, changed, or cannot confirm.
argument-hint: <slug> [--scope scope.json]
allowed-tools: Bash, Read, Write, WebFetch
---

# /bbw-recheck

A finding is only as good as its last re-run. Endpoints get hardened, parameters
change meaning, and a claim that was true on Tuesday is a retraction on Thursday.
`references/31-governed-requests.md`.

**Input:** `$ARGUMENTS` — the finding slug under `findings/`.

```
/bbw-recheck orders-bola --scope scope.json
/bbw-recheck login-mfa --scope scope.json --profile quiet
```

---

## Step 0 — The two numbers

```
Acme — surface age 5 — median payout 12 days — one slug, one verdict
```

## Step 1 — Is there anything to replay

```bash
ls findings/orders-bola/ | grep -E 'replay|capture'
```

A folder captured with `--no-replay` has nothing to re-send. That is a deliberate
choice, not an accident: re-capture with replay enabled if this finding is going to
be reported.

## Step 2 — Re-run

```bash
python tools/recheck.py orders-bola --scope scope.json --profile quiet
```

Every `*-request.replay` goes back through `gate.py` and the same per-host bucket
as the original capture. The comparison is against `capture.jsonl`:

| Verdict | Condition |
|---|---|
| `still reproducible` | same status, same body hash |
| `fixed` | was 2xx, now 401/403/404/410 |
| `changed` | anything else moved |
| `cannot confirm` | gate denied, no replay, or the request failed |

Exit `0` for `still reproducible`/`changed`, `1` for `fixed`/`cannot confirm`.

## Step 3 — Read `changed` properly

`changed` is the interesting verdict and the easiest to misread:

- Body moved, status did not → a field renamed, an object moved, or data redacted.
  Sometimes the bug got worse; read the new body.
- Moved to `500` → your input now breaks the handler. That is a **different**
  finding, not the same one.
- Moved to `200` with unfamiliar data → check the account before the claim; it may
  be your own test object, not a fix.

Never report from `recheck.json` alone. Open the captured pair.

## Step 4 — Decide

| Verdict | Action |
|---|---|
| `still reproducible` | `/bbw-report <slug>` now, with the new timestamp |
| `fixed` | drop it, or note "fixed before report" if you can prove prior state |
| `changed` | re-read, re-quote, re-verify with `/bbw-send verify` |
| `cannot confirm` | do not report; re-run until it answers or mark the intent `blocked` |

## Step 5 — Record it

`recheck.json` is written next to the evidence and one line is appended to
`notes.md`, so the history is visible without opening the folder.

```bash
python tools/graph.py node set 7 --status done --body "recheck 2026-12-05: still reproducible"
```

---

## Output shape

```
  pair 001  still reproducible  (200 -> 200)
  pair 002  fixed  (200 -> 403)
changed
file findings/orders-bola/recheck.json
```

## Stop conditions

- `fixed` on every pair → the case is dead; do not write it.
- `cannot confirm` twice → host down or scope wrong; mark `blocked`, move on.
- `changed` on the only pair that mattered → re-verify the quote before any claim.
- `still reproducible` but the quote no longer appears → the data changed even if
  the status did not; re-capture.
