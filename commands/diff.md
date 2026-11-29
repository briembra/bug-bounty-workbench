---
description: Diff two versions of a target to find the newest surface — bundles, inventories, API specs, repos.
argument-hint: <old file> <new file> | <host>
allowed-tools: Bash, Read, Write, WebFetch
---

# /bbw-diff

New code is where the bugs are. This command turns "a release happened" into a
ranked list of endpoints to test. `workflows/14-new-surface-diff.md`,
`references/27-modern-techniques-2026.md`.

**Input:** `$ARGUMENTS` — two files to diff, or a host to look for versions of.

```
/bbw-diff app-old.js app-new.js
/bbw-diff old.har new.har
/bbw-diff https://app.acme.com
```

---

## Step 0 — The two numbers

```
Acme — surface age 5 (release 2 days ago) — median payout 18 days — starting on the diff
```

Surface age 0 with nothing changed → say `dead — nothing new in scope` and take
the next target (`AGENTS.md` §6.1). Do not grind a frozen surface.

## Step 1 — Get both versions

| Target | Old | New |
|---|---|---|
| JS bundle | last week's saved copy, a CDN version, Wayback | today's |
| Traffic | last session's HAR | today's HAR |
| API spec | yesterday's `openapi.json` | today's |
| Repo in scope | `git show HEAD~20:src/` | `HEAD` |
| Mobile | previous APK/IPA | current |

No old copy? Wayback, a pinned CDN path, an old release tag, or `staging.`
which often runs the next release.

## Step 2 — Diff

```bash
# JS bundles
python tools/jsdiff.py app-old.js app-new.js --markdown engagements/<program>/new-surface.md

# captured traffic
python tools/har.py old.har -o old.json
python tools/har.py new.har -o new.json
python tools/jsdiff.py old.json new.json --inventory-diff --markdown engagements/<program>/new-endpoints.md

# API spec
python tools/openapi.py new-openapi.json --markdown engagements/<program>/api.md
```

## Step 3 — Rank what appeared

| Signal | + |
|---|---|
| takes an object id | 3 |
| write method | 2 |
| no declared auth | 3 |
| new host or subdomain | 2 |
| touches money, files, roles | 2 |
| legacy version prefix, deprecated | 1 |

Top three only.

## Step 4 — Run one class

| Endpoint looks like | Run |
|---|---|
| `/orders/{id}`, `/files/{id}` | `/bbw-idor` |
| `/admin/`, role change, permission field | `/bbw-auth` |
| URL parameter, webhook, import, avatar | `/bbw-ssrf` |
| search, filter, template name | `/bbw-injection` |
| checkout, coupon, refund, credit | `/bbw-logic` |
| `POST /api/chat`, agent, tool call | `/bbw-ai` |

One class, to conclusion. 60 minutes or 150 requests.

## Step 5 — Keep the map

Write `engagements/<program>/new-surface.md` even when nothing was found. Next
release you diff against it, and the new-new surface is smaller and more obvious.

---

## Output shape

```
new: 12   gone: 3   new hosts: pay.acme.dev
top: POST /api/v3/payouts/{id}/release — object id, write, no auth declared
class: /bbw-idor on the three object rows
map: engagements/acme/new-surface.md
```

## Stop conditions

- Diff empty and surface age 0 → dead, next target.
- Everything new is a build hash or a static asset → dead.
- A new host resolves out of scope → note it, do not test it.
