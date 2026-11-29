# Workflow 14 — Hunt the new surface

New code is where the bugs are. Not because new code is worse, but because it
has not been attacked yet: no reports, no hardened WAF rules, no triager has
seen it. This workflow is the fast path from "a release happened" to "a request
on the new thing".

Time box: 45 minutes. If the diff is empty, that is the answer — go to the next
target (`AGENTS.md` §6.1).

---

## Step 0 — The standing check

```
Acme — surface age 5 (release 2 days ago) — median payout 18 days — starting on the diff
```

If surface age is 0 or 1 and nothing changed, do not run this workflow.

---

## Step 1 — Get the two versions (5 min)

Whatever the target is, you need an old copy and a new copy of the same artefact.

| Target | Old copy | New copy |
|---|---|---|
| Web app | `app.2025-11-01.js` you saved last week | today's bundle |
| Mobile | previous APK/IPA | current |
| API | yesterday's `openapi.json` | today's |
| Captured traffic | last session's HAR | today's HAR |
| Repo in scope | `git show HEAD~20:src/` | `HEAD` |

If you have no old copy, get one from a public source: the Wayback Machine, a
CDN that keeps versions, an old release tag, or a second environment
(`staging.` often runs the next release).

---

## Step 2 — Diff the surface (10 min)

```bash
# JS bundles
python tools/jsdiff.py old.js new.js --markdown engagements/acme/new-surface.md

# inventories from captured traffic
python tools/har.py old.har -o old.json
python tools/har.py new.har -o new.json
python tools/jsdiff.py old.json new.json --inventory-diff --markdown engagements/acme/new-endpoints.md

# API specs
python tools/openapi.py new-openapi.json --markdown engagements/acme/api-new.md
```

Read the added list first, then the removed list — a removed endpoint that still
answers is a live orphan.

---

## Step 3 — Rank the new endpoints (5 min)

For each new endpoint, score it:

| Signal | Points |
|---|---|
| Takes an object id | +3 |
| Is a write method | +2 |
| Has no declared auth | +3 |
| Is a new host or a new subdomain | +2 |
| Touches money, files, or roles | +2 |
| Is deprecated or a legacy version prefix | +1 |

Top three only. Do not fan out.

---

## Step 4 — Run the class the endpoint suggests (20 min)

| The endpoint looks like | Run |
|---|---|
| `/orders/{id}`, `/files/{id}`, `/users/{id}` | `workflows/03-hunt-idor.md` |
| `/admin/`, a role change, a permission field | `workflows/04-hunt-auth-bypass.md` |
| a URL parameter, webhook, import, avatar | `workflows/05-hunt-ssrf.md` |
| a search, a filter, a template name | `workflows/07-hunt-injection.md` |
| a checkout, a coupon, a refund, a credit | `workflows/08-hunt-business-logic.md` |
| a `POST /api/chat`, an agent, a tool call | `workflows/16-ai-agent-hunt.md` |

One class, to conclusion. 60 minutes or 150 requests.

---

## Step 5 — Report the diff, not the bug

Even when nothing is found, the diff is an artefact. Write
`engagements/<program>/new-surface.md` with the added endpoints, the class you
ran, and the result. Next release, you diff against this file and the new-new
surface is smaller and more obvious.

That is how a target gets mapped over months without grinding it in one week.

---

## Failure modes

- **Diffing minified bundles by eye.** Use `tools/jsdiff.py`; it normalises ids so
  `/orders/1` and `/orders/2` do not look like a change.
- **Treating every added path as new.** Some are build hashes. Filter to paths
  with more than one segment and no file extension.
- **Running five classes on ten endpoints.** One class, three endpoints, to
  conclusion.
- **Ignoring the removed list.** A route removed from the bundle but still served
  is an orphan with no UI and no tests.
