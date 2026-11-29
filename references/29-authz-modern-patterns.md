# 29 - Authorization, the modern patterns

Authorization has been the top class for five years and it is still where the
money is. What changed is the *shape*: the flat `/user/123` id swap is heavily
tested and heavily fixed. The bugs moved to objects with more than one id, to
bulk endpoints, to the second route to the same data, and to the service that
trusts the one in front of it.

This page is the working list. `references/06-authorization-idor-bola.md` has the
class fundamentals; this is what to do in 2026.

---

## The one test that decides everything

Before any bypass claim, send a value that cannot exist:

```
GET /api/v2/orders/zzzz-does-not-exist-9911
```

- `404` / `not found` → the control is object-level. A `200` on another user's
  id is a real bypass.
- `200` with a fresh empty object, or a new id minted → get-or-create. You have
  no oracle. Everything you "proved" is the namespace, not the guard.
- `500` → the handler assumes existence. Note it, then move on; that is a bug of
  a different class.

Do this **before** the second account, not after. It saves hours.

---

## Pattern 1 — Nested objects, deepest id

```
/orgs/{org}/projects/{proj}/files/{file}
```

The check is almost always on `org`. Nobody checks `file` because "you can only
reach it through org". That assumption is the bug.

**Test:** two accounts, each with an org. A's org contains a project; B's
project contains a file. Then send A's session with B's `file` id and A's `org`
id, and every combination:

| org | proj | file | What it proves |
|---|---|---|---|
| A | A | B | file id not checked |
| A | B | B | project not checked |
| B | B | B | nothing checked on the whole path |
| A | A | nonexistent | is the file id an oracle at all |

Four requests. One of them usually answers 200.

---

## Pattern 2 — Bulk and batch endpoints

```
POST /api/v2/orders/batch   {"ids": ["1001","2002","3003"]}
```

The single-object endpoint was fixed years ago. The batch handler loops and
returns whatever the query found. Mixed ownership returns a mix.

**Test:** half your ids, half the other account's. Count how many come back.
A partial success is the finding — the report says "3 of 6 ids belonging to
another user were returned".

Same shape on: `DELETE` with an id list, `PATCH` with a map of id→value, export
jobs, and GraphQL `nodes(ids: [...])`.

---

## Pattern 3 — The second route to the same data

Version prefixes are not migrations. They are parallel surfaces with separate
guards.

```
/api/v2/orders/{id}   → 403 for another user
/api/v1/orders/{id}   → 200
```

**Test:** for every object endpoint you have, strip the version, bump it, try
`/internal/`, `/legacy/`, `/admin/api/`, and the mobile prefix. Compare the guard
behaviour. A v1 route that still works is a finding even if the app "does not use
it" — the server serves it.

Also try the same data through a different representation: the HTML page, the
JSON API, the CSV export, the PDF generator, the RSS feed, the sitemap.

---

## Pattern 4 — Export, report, and search

```
GET /api/v2/reports/export?from=...&to=...&team=...
GET /api/v2/search?q=...
```

Exports run the list query with fewer guards because they were built by a
different team, later, for a dashboard. Search runs a query the list endpoint
never exposes.

**Test:** take the filter parameters from the UI and change them to the other
account's identifiers. Take the export endpoint and remove the filter entirely.
Compare row counts. "Export returned 4,102 rows belonging to other tenants" is
the strongest possible impact sentence.

---

## Pattern 5 — GraphQL node and field-level authz

```graphql
{ node(id: "VXNlcjoy") { ... on User { email privateNotes } } }
```

Two bugs live here: the global id resolves any object (`node`, `nodes`,
`nodeById`), and the field resolvers do not check ownership even when the parent
object was fetched legitimately.

**Test:** enumerate the schema (`tools/graphql.py`), find every field that takes
an id, and query it with the other account's id. Then check whether *sensitive
fields* on your own object are gated by a different rule than the object itself.

---

## Pattern 6 — State machines and role changes

```
POST /api/v2/orgs/{org}/members/{member}/role   {"role":"admin"}
```

Authorization on a state transition is different from authorization on a read.
The checks that get skipped:

- can a member promote themselves
- can a member promote someone else in an org they do not belong to
- can an invitation be accepted for an org you were never invited to
- can an object be moved between tenants (`tenant_id` in the body)
- can a completed order be moved back to `pending` and refunded twice

**Test:** every transition endpoint with the other account's object id, then with
your own object but the other account's tenant in the body.

---

## Pattern 7 — The service that trusts the service

```
browser → api.example.com (checks auth) → internal-svc (trusts api.example.com)
```

If `internal-svc` is reachable — a subdomain, a direct IP, a debug port, a
service-to-service path on the same host — the auth is gone. The check lives in
the caller.

**Test:** find the internal hostnames in JS, mobile strings, error traces, and
`/openapi.json`. Resolve them. If one answers without a session, you are in the
service that was never meant to be public.

Same class: a `X-Internal-Request: true` header, a shared secret in a mobile app,
a `?internal=1` flag, and the `X-Forwarded-For: 127.0.0.1` bypass.

---

## Pattern 8 — Object id in a place nobody tests

The id is not always in the URL.

| Location | Example |
|---|---|
| Cookie | `tenant=42` — change it, the session stays valid |
| JWT claim | decode, edit `org_id`, check whether the server trusts the claim over the DB |
| Header | `X-Org-Id`, `X-Tenant`, `X-Account` |
| Body field on a GET-equivalent POST | `{"userId": 7}` |
| Path on a different host | the same id on `api.` vs `internal-api.` |
| Filename | `/download/{tenant}/{file}.pdf` |
| Referer-derived | server reads the org from the referer |
| Subdomain | `acme.example.com` vs `other.example.com` sharing a session |

**Test:** `tools/authz.py` covers the URL and the two-session body-free case.
Cookies and claims need a hand-built pair — decode the JWT with
`tools/jwt_tool.py`, change one claim, resend.

---

## Pattern 9 — Missing function-level authorization

The object is yours; the *function* is not.

- a normal user calling `POST /api/admin/users/{id}/reset-password`
- a normal user calling the internal "impersonate" endpoint
- a normal user reaching a debug route (`/debug/pprof`, `/actuator/env`,
  `/_next/../api/internal`)
- a normal user calling the same endpoint the admin UI calls, with their own
  session, and it works because the check was only in the UI

**Test:** the JS bundle for the admin panel is public. Every route it calls is a
candidate. Call them with a normal session.

---

## The pass, in order

1. Map objects: every id in a path, query, body, cookie, claim.
2. Run the oracle test on one of them. Learn whether the endpoint has a control.
3. Two accounts. Swap one id at a time, deepest first.
4. Bulk, export, search, GraphQL, websocket.
5. The second route and the second host.
6. State transitions and role changes.
7. Internal services.

`tools/authz.py` automates step 3 for GET URLs. `tools/har.py` builds the
inventory that feeds it. `tools/openapi.py` ranks the spec when there is one.

---

## What makes it a report

- Two accounts you control, named in the report.
- The victim object id, and the proof it belongs to the other account.
- The exact request, the exact response, the field that should not be there.
- The oracle result: what a non-existent id returns.
- Impact as a sentence: "any authenticated user can read every order in the
  system by iterating ids" — and the number you counted before stopping.

Redact the values. Keep the shape. Stop at three records.
