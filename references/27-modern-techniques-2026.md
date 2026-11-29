# 27 - Modern techniques, 2026 edition

The classes that paid in the last eighteen months, with the request shape that
finds each one. This is not a list of bug names — it is a list of *places where
the modern stack forgets to check something*.

Sources behind this page: OWASP Top 10:2025, OWASP Top 10 for Agentic
Applications 2026, PortSwigger's Top 10 Web Hacking Techniques of 2025, the
HackerOne 2026 Security Research Report, and the CWE Top 25 2025. Where a
technique is new, the year it started paying is named.

---

## 1. Parser differentials (2025 →)

**Why it pays now.** Every stack has three parsers for the same request: the
edge (Cloudflare/Akamai/Fastly), the framework, and the application. Each one
decides differently what the request *is*. The gap is the bug.

The five gaps that keep producing:

| Gap | How to test | What it gets |
|---|---|---|
| Header count | Send the same header twice with different values | Auth check reads the first, the app reads the last |
| Path normalisation | `/api/v1/../v1/admin`, `%2e%2e`, `/api//v1/admin`, `;` params | Route the front door to a different handler than the one it guards |
| Content-Length vs Transfer-Encoding | Both set, chunked body | Request smuggling, cache poisoning, auth bypass at the edge |
| Unicode normalisation | Fullwidth chars, `%EF%BC%8F`, combining marks | A filter sees `admin`, the app sees `аdmin` (Cyrillic а) |
| JSON duplicate keys | `{"role":"user","role":"admin"}` | Validator reads one, consumer reads the other |

**How to work it.** For every endpoint that enforces something, find the
*two* components that read the request. Then make them disagree. One request,
two interpretations, one of them unauthorised.

`tools/authz.py` will not find these — they need a hand-written request pair.
`references/16-caching-and-protocol.md` has the smuggling mechanics.

---

## 2. Broken access control is still the top class (OWASP A01:2025)

Four of the last five years, authorization has been the number one risk, and it
is still the number one payout. OWASP:2025 keeps A01 as Broken Access Control
and the CWE Top 25 moved **Missing Authorization (CWE-862)** up five places and
**Authorization Bypass Through User-Controlled Key (CWE-639)** up six.

The modern shape is not `/user/123`. It is:

- **Nested objects** — `/orgs/{org}/projects/{proj}/files/{file}`. The check
  exists on `org` and not on `file`. Test the *deepest* id, not the top one.
- **Bulk endpoints** — `POST /api/batch` with ten ids. One of them is checked.
- **Export and report endpoints** — `/export?filter=...` runs the same query
  as the list endpoint with fewer guards.
- **GraphQL node lookups** — `node(id: "...")` resolves any global id.
- **Websocket subscriptions** — auth at connect, never at message.
- **The second path to the same object** — `/api/v2/orders/{id}` checks,
  `/api/v1/orders/{id}` does not. Version prefixes are not migrations, they are
  parallel surfaces.

**The oracle test first.** Before claiming a bypass, send an id that cannot
exist. If it answers like a real object, the endpoint is a get-or-create and you
have no oracle (`AGENTS.md` §4, scope-of-control rule).

---

## 3. Source code in scope (2025 → 2026)

HackerOne's 2026 report records source-code reports roughly tripling. Programs
now hand over repos, and the fastest bug in a repo is not a fuzzing result — it
is the authorization check that is missing on one route.

**The pass, in order:**

1. **Route table first.** Find the router (`routes.rb`, `urls.py`, `routes/*.ts`,
   `@RestController`, `HandleFunc`). Every route is a test case.
2. **Middleware order.** The auth middleware is applied to a group. Find the
   routes registered *outside* that group. That is the whole bug, in one diff.
3. **Mass assignment.** Every `Model(**request.json)`, `Object.assign`,
   `update_attributes(params)`. Look for `role`, `is_admin`, `tenant_id`,
   `price`, `balance` reaching the model.
4. **Raw SQL.** `f"SELECT ... {x}"`, `query("..." + x)`, `$queryRawUnsafe`.
5. **Secrets in history.** `git log -p -S "password"`, `-S "api_key"`, then the
   files that were deleted but never rotated.
6. **Tests as documentation.** The test fixtures show you the object graph, the
   roles, and which ids are considered "another user's".

Workflow: `workflows/15-source-review.md`. Checklist:
`checklists/source-review.md`.

---

## 4. XS-Leaks and the ETag length leak (2025)

Cross-site leaks came back because browsers kept SameSite strict and attackers
moved to *side channels that need no JavaScript in the victim's origin*.

The 2025 technique worth knowing: **ETag length as an oracle**. A conditional
request with `If-None-Match` tells you only 304/200 — but the *size* of the
response, or the timing, or whether the cache entry exists, leaks one bit about
authenticated content. Repeat with different queries and you reconstruct data.

Test surface: any endpoint that returns `ETag`, `Last-Modified`, or a cache
status that differs for logged-in users, and that accepts a query parameter.
The bug is a cache key that omits the user.

Also live: `window.length` frame counting, `:target` + `scroll-to-text`,
`Cross-Origin-Opener-Policy` gaps, and error-message oracles on `no-cors`
requests.

---

## 5. SSRF via redirect loops (2025)

The classic SSRF filter validates the URL you send. It does not validate the URL
the server *ends up* at after following redirects. The 2025 pattern: a public
URL you control that 302s to `http://169.254.169.254/latest/meta-data/`, with the
redirect chain bouncing between two of your hosts to exhaust the validator's
single-hop check.

Test: any parameter that takes a URL (webhook, avatar, import, preview, PDF
generator, RSS). Point it at your host, log the hit, then redirect to internal.

`data/sinks.txt` lists the parameter names.

---

## 6. ORM leaks and error-based disclosure (2025)

Frameworks now hide SQL errors by default — except when a serializer, an ORM
debug page, or a Prisma/TypeORM/Drizzle error reaches the client with the query
and the schema in it. That is a free map of the database.

Test: send a type confusion (string where int is expected, array where object),
then read the 500. A stack trace is a finding if it leaks a query, a path, an
env var, or a secret.

---

## 7. Error-based SSTI (2025)

Blind template injection used to need a time delay. The modern path is to make
the template engine *throw* with your payload inside the error message, which
the app echoes. Cheaper, faster, works where output is not reflected.

Test: `{{7*7}}`, `${7*7}`, `<%= 7*7 %>`, `#{7*7}`, `*{7*7}` in every field that
looks like it reaches a template — name, subject, filename, template selection.

---

## 8. Next.js internal cache poisoning (2025)

Next.js caches rendered routes by a key that has historically ignored some
request headers. Poison the cache with a crafted request, and the next visitor
gets your version of the page — including your script.

Test: `x-middleware-subrequest`, `x-forwarded-host`, `rsc: 1`, `next-router-*`
headers on a cached route. Check `x-nextjs-cache: HIT` in the response.

Only worth doing where the program accepts cache poisoning. It is an
availability-adjacent bug, so read the rules first.

---

## 9. SOAPwn and legacy service surfaces (2025)

SOAP endpoints still exist inside enterprises and are rarely in the modern test
plan. `.NET` `XmlSerializer`/`SoapFormatter` deserialisation in a SOAP action
gives RCE where the endpoint is reachable.

Find them: `/ws/`, `?wsdl`, `.asmx`, `Service.svc`, `soap12:`, `urn:` namespaces
in JS or mobile strings. If you find a WSDL, the operations are the endpoints and
the types are the payload shapes.

---

## 10. AI and agent surfaces (2025 → 2026)

The HackerOne 2026 report: AI-related reports up 222%, **system prompt leakage
up 557%**. Programs are paying for prompt disclosure because prompts contain
internal hostnames, tool names, and business rules.

OWASP published a separate **Top 10 for Agentic Applications (2026)** because
agents break the LLM threat model in a specific way: the model can *act*.

| OWASP Agentic 2026 | What it means on a bounty |
|---|---|
| ASI01 Agent Goal Hijack | Injected content redirects the agent's task — the agent does the attacker's work with its own credentials |
| ASI02 Tool Misuse | The agent calls a tool with attacker-chosen arguments; the tool trusts the agent |
| ASI03 Identity & Privilege Abuse | Agent holds a token broader than the user's; confused deputy |
| ASI04 Agentic Supply Chain | Third-party tool/plugin/MCP server with more access than the agent |
| ASI05 Unexpected Code Execution | Agent-generated code runs server-side |
| ASI06 Memory & Context Poisoning | Persistent memory keeps the injection across sessions |
| ASI07 Insecure Inter-Agent Comms | Two agents trust each other's messages |
| ASI08 Cascading Failures | One poisoned input propagates through the pipeline |
| ASI09 Human-Agent Trust Exploitation | The UI presents model output as verified fact |
| ASI10 Rogue Agents | An agent keeps acting after the user stops it |

**What to actually test.** Every agent has a tool list. Get it (`ASI01`,
`ASI02`), then check whether the *tool* re-checks authorization when called
directly. A tool that trusts the agent is a BOLA with a language model in front
of it. That is the report that pays.

`references/15-ai-and-llm-surfaces.md` for the request shapes,
`workflows/16-ai-agent-hunt.md` for the pass order.

---

## 11. Supply chain and CI surfaces

- **GitHub Actions**: `pull_request_target` with a checkout of the PR head,
  `${{ github.event.issue.title }}` inside a `run:` block, unpinned third-party
  actions, `workflow_run` with secrets.
- **Package registries**: a dependency confusion candidate is a package name
  that exists internally and not publicly.
- **Preview deployments**: `*.vercel.app`, `*.netlify.app`, `*.pages.dev` behind
  the same auth as production, or behind none. Often in scope via wildcard, often
  not in the test plan.

---

## 12. What changed in scoring

- **Missing authorization (CWE-862)** moved up five places in CWE Top 25 2025.
  Triagers now recognise it without a chain. Say "any user can read X" plainly.
- **Exposure debt** is the HackerOne 2026 frame: criticals are fixed 61% faster
  but the valid-unresolved backlog grew 131%. Translation for a hunter: reports
  that are *clear and reproducible* get triaged; ambiguous ones join the backlog.
  A tight report is now worth more than a clever one.
- **AI-generated report volume is up 222%.** Triagers are pattern-matching for
  slop. A report with a real request, a real response, and a two-account proof
  stands out immediately. Never submit a report you did not reproduce.

---

## The short version

1. Authorization, deeper than last year: nested ids, bulk, export, GraphQL node,
   websocket, and the v1 route that never got the fix.
2. Parser differentials: make two components disagree about what the request is.
3. Source code in scope: read the router and the middleware group first.
4. Agent surfaces: get the tool list, call the tools directly, check whether the
   tool re-authorises.
5. Reproducibility beats cleverness, every time, in 2026.
