# Changelog

## 1.5.0 — 2026-12-05

The engagement gets a memory and every reportable request gets a gate.

The method knew how to hunt. It had no answer for "what have I already tried, on
which asset, and what happened" — so coverage lived in the hunter's head and died
there. And a finding's evidence was whatever the last Burp tab happened to show.

**Five new tools, all stdlib-only.**

- `tools/graph.py` — the engagement graph: two linked SQLite graphs, one for assets
  (root domain, subdomain, ip, service, app, endpoint) and one for exploration
  (goal, intent, fact, finding, hint), joined by anchors. `coverage` prints which
  assets have a finished intent; `next` prints the queue — open intents first, then
  every live asset nothing has been anchored to. A finding that does not hang off
  an asset cannot be created.
- `tools/gate.py` — two questions, one tool. `check` answers "is this URL or host in
  scope": wildcard semantics with the apex rule, exclusions before inclusions, CIDR
  for IPs, DNS resolution, and an **ask** when a name resolves into private or
  link-local space. `argv` answers "may this command run": rules are argv prefixes,
  not substrings, so `["git","push"]` matches `git push --force` and not
  `git -C /repo push`. Compounds, redirects, subshells and wrappers inherit no
  allow, and a built-in deny list covers the ways to destroy a box or a database.
  Exit codes are shell-usable: 0 allow, 3 ask, 4 deny.
- `tools/send.py` — one governed request in four steps: gate, pace, send, record. A
  per-host token bucket in `.bbw/noise.json` (quiet 2/s, balanced 5/s, aggressive
  20/s) so separate invocations share one budget; no silent redirect follow; no
  `POST` retry; `DELETE`/`PUT`/`PATCH` need `--allow-write`. Captures
  `NNN-request.http` / `NNN-response.http` with a sha256 for each, redacts
  Cookie/Authorization/API-key headers on both halves, keeps an unredacted replay
  file, and records `body_sha256` for later comparison. `verify` checks the pairs,
  the hashes, the auth wall and every string in `quote.txt`.
- `tools/matrix.py` — two roles or two tenants from HAR captures, paths normalised
  so an id is not new surface, and the four rows that matter: `authz-gap`,
  `bola-candidate`, `write-candidate`, `hidden-surface`.
- `tools/recheck.py` — replays a finding through the same gate and bucket and
  records `still reproducible` / `fixed` / `changed` / `cannot confirm`, with
  `recheck.json` and one line in `notes.md`.

**Four new commands.**

- `/bbw-graph` — init, load the surface, turn the plan into intents, work the queue
  under a budget, anchor the finding, read the holes.
- `/bbw-send` — the four-step request, define-the-claim-first, then verify before
  writing a word.
- `/bbw-matrix` — two HAR captures, the authz table, then prove one row with a real
  request.
- `/bbw-recheck` — the retest, and how to read `changed` without misreading it.

**Two new references.**

- [`references/30-engagement-graph.md`](references/30-engagement-graph.md) — the two
  graphs, anchors, the coverage ledger, the intent queue, the budget table, and the
  failure modes (coverage stuck at 0%, findings that cannot be reproduced).
- [`references/31-governed-requests.md`](references/31-governed-requests.md) — gate
  grammar, noise profiles, capture layout, the three hashes and what each one
  proves, verification levels, and the retest verdict table.

**Contract changes.**

- `AGENTS.md` §2 now defines three evidence levels — `captured`, `verified`,
  `reproducible` — and says to report only `verified`.
- `AGENTS.md` §3 names `send.py` as the enforcing path for the rate caps and
  `gate.py argv` for command gating.
- `AGENTS.md` §6.1 gains the per-intent budget table and the `graph.py node set`
  step in the pivot procedure, so a dead intent is recorded instead of remembered.

## 1.4.0 — 2026-11-29

More tools, more surface, research behind both.

**Six new tools, all stdlib-only.**

- `tools/har.py` — HAR or Burp XML export → endpoint inventory and a markdown
  surface map. Normalises ids, tags params by class, and lists the
  **authorization test surface** (object ids in paths and params).
- `tools/openapi.py` — rank an OpenAPI/Swagger spec by test value: object id, no
  declared auth, write method, deprecated-but-routed, object ref in the body.
- `tools/authz.py` — two sessions, one URL list, GET only. Flags where both
  accounts get the same answer, suppresses public resources with an anonymous
  probe, rate limited and capped.
- `tools/jsdiff.py` — extract endpoints from a JS bundle, or diff two bundles or
  two `har.py` inventories. Ids normalised, so a new id is not new surface.
- `tools/ev.py` — rank programs by expected value per hour (median bounty, payout
  speed, recent resolutions, surface age, new assets, crowding). Missing fields
  become stated assumptions.
- `tools/report_lint.py` — the mechanical half of the submission gate: title,
  summary, numbered steps, request line, response status, impact language,
  evidence, scope, two accounts, CVSS, redaction, placeholders, length.

**Three new references.**

- `references/27-modern-techniques-2026.md` — parser differentials, modern
  authorization shapes, source in scope, XS-leaks and the ETag length oracle,
  SSRF via redirect loops, ORM and error-based disclosure, error-based SSTI,
  Next.js cache poisoning, SOAPwn, agent surfaces, supply chain, and what changed
  in scoring. Built from OWASP Top 10:2025, OWASP Agentic Top 10 2026,
  PortSwigger Top 10 Techniques 2025, the HackerOne 2026 report and CWE Top 25
  2025.
- `references/28-source-review.md` — route table, guard order, sinks, secrets,
  tests as documentation, and how to prove a code finding against the running app.
- `references/29-authz-modern-patterns.md` — nested objects, bulk endpoints,
  second routes, exports, GraphQL node lookups, state machines, confused-deputy
  services, ids in cookies and claims, missing function-level authz.

**Three new workflows, two new checklists.**

- `workflows/14-new-surface-diff.md`, `workflows/15-source-review.md`,
  `workflows/16-ai-agent-hunt.md`.
- `checklists/modern-2026.md`, `checklists/source-review.md`.

**Two new commands** — `/bbw-diff` and `/bbw-source`. 27 total.

**Data** — `data/sinks.txt` (SSRF/redirect/file parameter names) and
`data/highrisk-params.txt` (names that have paid before, with the class).

**`references/15`** gains the OWASP Top 10 for Agentic Applications 2026 table
(ASI01–ASI10), the test that actually pays (get the tool list, call the tools
directly, check whether the tool re-authorises), and the HackerOne 2026 numbers.

## 1.3.7 — 2026-11-27

Namespace is not an object. Re-run before you write up.

- `AGENTS.md` §4 gains the **scope-of-control rule**: a difference between two
  hosts, tenants, namespaces or base paths is a namespace difference until a value
  that cannot exist proves otherwise. One request decides it — send
  `zzzz-does-not-exist-9911` through the same path. Answers like a real object →
  get-or-create, no oracle, no bypass. Answers `404`/`create` → object-level guard.
- Two corollaries recorded from a live engagement that produced a withdrawn High:
  a control that varies by namespace is not an access control, and a get-or-create
  endpoint leaks nothing about existence (an "N/N objects exist" result usually
  means you minted N/N yourself).
- **Re-run rule**: results decay. Before any write-up, re-run the three requests the
  finding depends on in the current session and paste the fresh output. If a re-run
  contradicts the note, mark it `RETRACTED` with the reason — never delete it
  quietly.
- `checklists/submission.md` gains a **Control level** gate between Validity and
  Evidence, so the check happens before the report is written rather than after.
- `SKILL.md` working rules state it once: prove the control guards the object.

## 1.3.6 - 2026-11-26

A dead target is a result, not a sentence.

- `AGENTS.md` §6.1 **Kill and pivot**: explicit kill criteria (150 requests or 60
  minutes on one class with no anomaly, three consecutive closed hypotheses,
  surface age 0, nothing paid in 90 days, a WAF that can only be beaten by
  breaking the rules, scope that resolves to nothing), then the order of
  operations — one line `dead — <reason>`, log to `engagements/<program>/dead.md`,
  next item from the shortlist, back to selection if the shortlist is empty.
- Never re-run the same class on the same asset without new information; a new
  payload list is not new information.
- `/bbw-hunt` gains **Step 2.5** with the time box and the kill rule, so leaving is
  arithmetic instead of a mood.
- `SKILL.md` and `commands/README.md` state it once, for every command.

## 1.3.5 — 2026-11-26

The standing check, everywhere.

- Surface age and payout speed are no longer a step inside `/bbw-programs`. They
  are a standing check applied to every target, in every command, before any
  mapping or probing.
- `SKILL.md` gains **The standing check** with the one-line format:
  `Acme — surface age 5 (scope expanded 3 weeks ago) — median payout 18 days — starting on acme-new.com`
- `AGENTS.md` §1 makes it binding under the authorization gate, including the rule
  that a stale surface means naming the newest in-scope asset instead of grinding
  the old flagship.
- `commands/README.md` states it once for all 25 commands, including a target
  dropped into chat with no command at all.

## 1.3.4 — 2026-11-26

Payout speed is part of the ranking.

- `references/01` gains **How fast it pays**: where each platform publishes
  response and payout medians, what to record per candidate, an expected-value
  formula that weights the payout wait, and the red flags (nothing paid in 90
  days, "at our discretion" with no history, one huge critical two years ago and
  silence since).
- Ranking in `/bbw-programs` is now surface age → payout speed → bounty floor →
  triage → exclusions → test accounts → scope shape. Shortlist carries the median
  payout days in its own column.
- Signal table gains a payout-speed row: under 30 days is good, 90+ is a warning.
- Rule of thumb: among candidates that pass the surface-age gate, prefer the one
  that pays a median you would accept, in under 30 days, recently.

## 1.3.3 — 2026-11-26

Default is the newest surface, not the flagship.

- `references/01` now leads with the point that most bugs on an old program are
  already found, and that going deep on an old target needs a named edge (stack
  knowledge, source access, a test account nobody else has, a class you are
  strong in).
- New scoring table: **months since the surface changed** — under 3 months is 5,
  3–6 is 4, 6–12 is 3, 12–24 is 1, older with thousands of resolved reports is 0
  and skipped. Score the newest asset, not the program.
- Explicit mined-out skip list (4+ years, 3,000+ resolved, no scope change in 12
  months, no app release in 18 months).
- `/bbw-programs` ranks surface age first as a hard gate and puts the score in its
  own column on the shortlist.
- `/bbw-hunt` gains **Step 0.5** — check how old the surface is before mapping,
  and name the newest in-scope asset when the handed target is the old flagship.
- Budget rule is now 90% newest surface / 10% flagship.

## 1.3.2 — 2026-11-26

Say less.

- `AGENTS.md` §5 is now a binding brevity contract: answer first, no preamble,
  three lines for a status, four for a finding, no recap, plain words, match the
  user's language, stop when done.
- `SKILL.md` gains **How to talk** with the same rules in short form.
- `commands/README.md` states the reporting shape once for all 25 commands.
- Platform reports are explicitly exempt: short for the user, complete for the
  triager.

## 1.3.1 — 2026-11-26

Freshness, in the program-selection path.

- `references/01-program-selection.md` gains **Freshness: hunt new surface, not
  new programs** — a signal table (scope updates, acquisitions, new features, v2
  APIs, newest certificates, app releases, migrations, deadline features, beta
  flows), where "new" misleads, and a 70/30 budget rule.
- `/bbw-programs --fresh` scores candidates on surface added in the last 90 days
  instead of program age.
- SKILL.md routes "where is there still low-hanging fruit?" to that section.
- Scope drift: save the scope on day one, re-run weekly, diff — every added asset
  is a lead that costs one command.

## 1.3.0 — 2026-11-26

`bbw-` prefix and `update`.

- Every command installs as `bbw-<name>.md`, so typing `bbw` in the agent lists
  all 25: `/bbw-hunt`, `/bbw-scope`, `/bbw-idor`, … Flat prefix rather than a
  `bbw:` namespace because `:` is invalid in Windows filenames and every agent
  accepts the flat form.
- `npx bug-bounty-workbench update` re-applies every recorded install from the
  version on disk, across both scopes, and removes files an earlier version
  wrote that this one no longer produces — so the rename from `/hunt` to
  `/bbw-hunt` cleans up after itself.
- `update --dry-run`, `--json`, `--agent`, `--global` behave as in `setup`.
- Install entries now record `version` and `previousVersion`.
- `tools/sync_commands.py` writes the same prefixed filenames.

## 1.2.0 — 2026-11-26

One-line install.

- npm package: `npx bug-bounty-workbench setup`. Detects Claude Code, OpenCode,
  Cursor or Codex, writes the 25 commands and the method into that agent's
  directories, records what it wrote in `.bbw-manifest.json`.
- `npx bug-bounty-workbench status` reports files present vs recorded;
  `uninstall` removes exactly what `setup` wrote and nothing else.
- Also installable before an npm release: `npx github:briembra/bug-bounty-workbench setup`.
- `bin/bbw.mjs` + `lib/agents.mjs` + `lib/install.mjs`, no dependencies,
  Node 18+.
- `PROMPT.md` down to a five-line block: run the npx command, read `SKILL.md` and
  `AGENTS.md`, reply in three lines.
- `INSTALL.md` leads with the npx path; plugin, Python and no-shell paths kept as
  fallbacks.
- Repository renamed to `bug-bounty-workbench`.

## 1.1.0 — 2026-11-26

Commands and installers.

- **25 slash commands** in `commands/`, one per stage and vulnerability class:
  `hunt`, `programs`, `scope`, `recon`, `surface`, `idor`, `auth`, `ssrf`, `xss`,
  `injection`, `files`, `logic`, `api`, `graphql`, `cloud`, `secrets`, `cache`,
  `takeover`, `mobile`, `ai`, `chain`, `score`, `report`, `dedup`, `submit`.
  Each names its input, its steps, its evidence standard, its output shape and
  its stop conditions.
- `commands/README.md` — index with the recommended chains.
- `INSTALL.md` — install paths for Claude Code (plugin and manual), OpenCode,
  Codex and Cursor, plus uninstall.
- `tools/sync_commands.py` — copies the 25 commands into an agent's command
  directory, converts frontmatter where the agent expects less, installs the
  skill for Claude Code and OpenCode. `--dry-run` supported.
- `.claude-plugin/plugin.json` + `.claude-plugin/marketplace.json`,
  `.codex-plugin/plugin.json`, `.cursor-plugin/plugin.json` — plugin manifests so
  the commands and skill are discoverable without any manual copying.
- `PROMPT.md` rewritten as the install prompt: clone, install for the current
  agent, load `SKILL.md` + `AGENTS.md`, report back in three lines, wait.
- `SKILL.md` gains a command index; `README.md` gains install and the 25-command
  table.

## 1.0.0 — 2026-11-26

First release.

- `SKILL.md` router with the three laws, the engagement loop, severity table,
  reporting shape, tooling quickstart, stuck-list, and hard stops.
- 26 reference documents covering program selection, scope, recon, attack
  surface, auth/session, BOLA/IDOR, injection, SSRF, XSS/client-side, file
  handling, business logic and payments, API/GraphQL, cloud, secrets and JS,
  AI/LLM surfaces, caching and protocol, subdomain takeover, mobile/thick
  clients, evidence, severity/CVSS, reporting, triage/dedup, opsec, tooling,
  chaining/escalation, and mindset.
- 13 workflows: new program, recon pass, IDOR, auth bypass, SSRF, XSS,
  injection, business logic, secrets, takeover, AI assistant, submit, dedup.
- 15 checklists including a submission gate.
- Report templates for Intigriti, HackerOne, Bugcrowd, YesWeHack, plus PoC and
  CVSS worksheets.
- 6 role prompts.
- 13 runnable tools with bounded defaults, standard library only.
- `PROMPT.md`: the single paste-able prompt. There is no plugin, manifest, or
  install step — an agent reads the prompt, loads `SKILL.md` and `AGENTS.md`,
  and follows the routes.
- Data files: severity matrix, common paths, takeover fingerprints, sensitive
  patterns, parameter list, JWT secret starter, subdomain wordlist.
