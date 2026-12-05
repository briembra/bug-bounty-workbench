---
description: One governed request — scope gate, per-host pacing, capture with hashes, then verify the evidence before writing anything.
argument-hint: <METHOD> <url> --finding <slug> [--quote "..."]
allowed-tools: Bash, Read, Write, WebFetch
---

# /bbw-send

Every request that ends up in a report goes through the same four steps: gate,
pace, send, record. `references/31-governed-requests.md`.

**Input:** `$ARGUMENTS` — method and URL, plus the finding slug.

```
/bbw-send GET https://api.acme.com/v1/orders/42 --finding orders-bola --quote "victim@acme.com"
/bbw-send POST https://app.acme.com/api/login --json '{"u":"t","p":"t"}' --finding login-token
/bbw-send verify orders-bola
```

---

## Step 0 — The two numbers

```
Acme — surface age 3 — median payout 14 days — one request, one claim
```

## Step 1 — Scope file or nothing

```bash
ls scope.json || python tools/scope.py --file scope.txt -o scope.json
python tools/gate.py check https://api.acme.com/v1/orders/42 --scope scope.json
```

`0` allow, `3` ask, `4` deny. A deny is final — do not add `--insecure`,
`--no-dns` or a proxy to get around it. If the host is genuinely in scope, fix
`scope.json`, because the scope text is the authority.

Ask means a human decides: a private-address answer, or a URL that matched nothing
cleanly. Confirm against the program page before `--yes`.

## Step 2 — Define the claim first

Before sending, write down what would make this a finding. That string becomes
`--quote`.

| Class | Quote |
|---|---|
| BOLA/IDOR | the victim's email, name or object field |
| BFLA | an admin-only value in the 200 body |
| Injection | the evaluated expression or the file contents |
| Logic | the price, credit or balance after the abuse |
| Auth | the token or session field that should not exist |

No quote, no finding. A `200` is not evidence; a `200` containing the other
account's data is.

## Step 3 — Send it

```bash
python tools/send.py GET https://api.acme.com/v1/orders/42 \
    --scope scope.json --finding orders-bola --quote "victim@acme.com"

python tools/send.py POST https://app.acme.com/api/orders \
    --scope scope.json --finding orders-bola \
    --header "X-Tenant: acme" --json '{"sku":"1","qty":1}'
```

- `--profile quiet` (default) unless you own the target.
- `--data @file` / `--json @file` when quoting a payload in a shell is painful.
- `--dry-run` to see the gate verdict, headers and byte count without sending.
- `DELETE`, `PUT`, `PATCH` need `--allow-write`. That is deliberate; a write
  finding gets its own slug so read evidence is never mixed in.
- A `3xx` is reported, not followed. The next hop is gated, and you decide.

## Step 4 — Read what landed

```bash
ls findings/orders-bola/
cat findings/orders-bola/001-request.http
cat findings/orders-bola/001-response.http
```

Cookie, Authorization and API-key headers are replaced with
`<redacted sha256:… len=…>` on both halves. The unredacted replay file is kept
separate (`--no-replay` to skip, `--no-redact` for a lab only).

## Step 5 — Verify before you write

```bash
python tools/send.py verify orders-bola
```

`verified` means: both halves present, hashes match the manifest, every quote
appears verbatim. Anything else is `unverified` with the reason printed — a 401/403
is a closed door, not a finding.

```bash
# only for the captures where the closed response is the comparison
python tools/send.py verify orders-bola --allow-auth-wall
```

## Step 6 — Record it

```bash
python tools/graph.py node set 7 --status done --body "200 with victim@acme.com in the body"
```

Then `/bbw-report` on the slug. Evidence that has not been anchored is evidence you
will lose.

---

## Output shape

```
gate  allow: wildcard: *.acme.com | api.acme.com -> 203.0.113.10
pace  waited 0.14s on api.acme.com (quiet)
done  200 OK 742 bytes
file  findings/orders-bola/001-request.http
file  findings/orders-bola/001-response.http
quote recorded (16 chars) for verify
verified: 1 pair(s), 1 quote(s)
```

## Stop conditions

- Gate deny → fix the scope file or drop the host. Never route around the gate.
- `--allow-private` ask → confirm with the program, or stop.
- Verify `unverified` on a quote → the claim is wrong; re-read the body.
- Verify `unverified` on a 403 → capture the comparison, do not report the denial.
- Three sends and the response has not changed → the intent is dead; mark it.
