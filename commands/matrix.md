---
description: Two-account (or two-tenant) permission matrix from HAR captures — finds the authz gaps, not the 401s you expected.
argument-hint: <role>=<file.har> <role>=<file.har> [-o matrix.json]
allowed-tools: Bash, Read, Write, WebFetch
---

# /bbw-matrix

Authorization is the top class, and the fastest way into it is a table. Capture
the same browsing session as two roles or two tenants, normalise the paths, and
read which endpoint answered 2xx for one and 403 for the other.
`references/29-authz-modern-patterns.md`, `references/06`.

**Input:** `$ARGUMENTS` — one `role=path.har` per role, at least two.

```
/bbw-matrix admin=admin.har user=user.har
/bbw-matrix tenant-a=a.har tenant-b=b.har -o engagements/acme/matrix.json
```

---

## Step 0 — The two numbers

```
Acme — surface age 4 — median payout 19 days — two roles, one matrix
```

## Step 1 — Capture both sessions

One HAR per role, from a browser devtools export or a `tools/har.py` run. Same
application, same feature set, roughly the same minutes of clicking:

| Role | Must do |
|---|---|
| `admin` / privileged | the full admin surface, plus one object read and one object write |
| `user` / unprivileged | the ordinary flow, the same object types, the same pages where possible |

If both roles are the same user's accounts, that is BOLA. If they are different
tenants, that is BOLA plus tenancy. Both are worth the table.

## Step 2 — Run it

```bash
python tools/matrix.py --har admin=admin.har --har user=user.har -o matrix.json
```

Paths are normalised before comparison, so `1001` and `2002` are the same row:

| Raw | Normalised |
|---|---|
| `/orders/1001` | `/orders/{id}` |
| `/users/550e8400-e29b-41d4-a716-446655440000` | `/users/{uuid}` |
| `/files/9f8e7d6c5b4a39281706f5e4d3c2b1a0` | `/files/{hex}` |

A new id is not new surface. Normalising first is what stops the matrix filling
with one row per object.

## Step 3 — Read the four candidate classes

| Class | Meaning | Next |
|---|---|---|
| `authz-gap` | one role 2xx, another 401/403 on the same normalised path | the missing object or function check |
| `bola-candidate` | `{id}`/`{uuid}` in the path, **both** roles 2xx | prove with the other account's id |
| `write-candidate` | non-GET answered 2xx | mass assignment, function-level authz |
| `hidden-surface` | only one role ever calls it | often the admin route the other role can reach |

`authz-gap` rows are the fastest money: the endpoint exists, the guard exists for
one role, and the other role is the test.

## Step 4 — Prove one row, not all of them

A matrix is a map, not a finding. Take the top `authz-gap` or `bola-candidate` row
and send the request yourself with the lower role's session:

```bash
python tools/send.py GET "https://api.acme.com/v1/users" \
    --scope scope.json --finding matrix-users-admin \
    --header "Cookie: session=<USER_SESSION>" --quote "<admin-only field>"
python tools/send.py verify matrix-users-admin
```

One proven row is a report. Four unproven rows are a spreadsheet.

## Step 5 — Record it

```bash
python tools/graph.py node add --kind finding --title "GET /v1/users 200 for user role" --asset 7
python tools/graph.py link 2 5 --rel yields
```

Then `/bbw-idor` or `/bbw-auth` for the deeper pass on the same family.

---

## Output shape

```
endpoint                                          admin        user
GET api.acme.com/v1/users                          200          403
GET api.acme.com/v1/orders/{id}                    200          200
POST api.acme.com/v1/orders/{id}/refund            200          403

authz gap (2)
  GET  api.acme.com/v1/users                        ok=['admin'] denied=['user']
  POST api.acme.com/v1/orders/{id}/refund           ok=['admin'] denied=['user']

object id in path, both roles allowed (1)
  GET  api.acme.com/v1/orders/{id}                  roles=['admin','user']

7 endpoints across 2 roles; 3 candidate(s)
file matrix.json
```

## Stop conditions

- One role only → the tool warns; an authz gap needs two. Capture the second.
- Every row is a 401/403 for the lower role → the guard is fine; move to another family.
- Every row is public for both roles → these are not objects, they are static; re-capture the authenticated flow.
- A candidate cannot be reproduced with `/bbw-send` → it was a HAR artifact (cached, prefetched, or a different host); drop it.
- More than five candidates → rank by object id + write method and take one.
