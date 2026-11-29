# Modern surface checklist — 2026

Run this when a target has shipped recently, when the classic classes are closed,
or when you want the current list rather than the 2021 one.

Reference: `references/27-modern-techniques-2026.md`.

---

## Standing check

- [ ] Surface age stated, 0–5, with the reason
- [ ] Median payout days stated
- [ ] Newest in-scope asset named, not the flagship

---

## Authorization (still the top class)

- [ ] Deepest object id tested, not just the top one (`/orgs/{o}/projects/{p}/files/{f}`)
- [ ] Oracle test run first: a non-existent id returns 404, not a new object
- [ ] Bulk endpoint tested with mixed ownership ids
- [ ] Export/report endpoint tested with the other tenant's filter
- [ ] Search endpoint returns other users' rows when the filter is removed
- [ ] GraphQL `node`/`nodes`/`nodeById` tested with another account's global id
- [ ] Websocket subscription checks ownership per message, not just at connect
- [ ] Second route to the same data tested: `/v1/`, `/internal/`, `/legacy/`, mobile prefix
- [ ] Same data through a different representation: HTML, CSV, PDF, RSS
- [ ] Object id in cookie, JWT claim, header, body, subdomain — all tested
- [ ] Function-level: admin endpoint called with a normal session

---

## Parser differentials

- [ ] Duplicate header with two values — does auth read the same one the app reads?
- [ ] Path normalisation: `..`, `%2e%2e`, `//`, `;`, trailing dot, case
- [ ] Unicode normalisation in a username, email, or role name
- [ ] Duplicate JSON keys with different values
- [ ] Content-Length + Transfer-Encoding together (only if the program allows it)

---

## SSRF

- [ ] Redirect chain from your host to an internal target
- [ ] DNS rebinding if the target resolves and re-resolves
- [ ] `169.254.169.254`, `metadata.google.internal`, `100.100.100.200`
- [ ] `file://`, `gopher://`, `dict://` if the client is liberal
- [ ] Blind: interactsh or your own listener, then a hit in the log

---

## Client-side

- [ ] XS-leak: ETag length, cache status, `window.length`, `:target`
- [ ] `postMessage` handler with no origin check
- [ ] `document.domain` set, or `Cross-Origin-Opener-Policy` missing on a sensitive page
- [ ] Prototype pollution reaching a sink in a client library
- [ ] `dangerouslySetInnerHTML` / `v-html` with user content

---

## Error-based disclosure

- [ ] Type confusion (array where object, string where int) — read the 500
- [ ] ORM error leaking the query, schema, or a path
- [ ] Debug route reachable: `/actuator/env`, `/debug/pprof`, `/_next/../api/internal`
- [ ] Stack trace with an env var or a secret

---

## SSTI

- [ ] `{{7*7}}`, `${7*7}`, `<%= 7*7 %>`, `#{7*7}`, `*{7*7}` in every text field
- [ ] Template name parameter (`?template=`, `?theme=`, `?layout=`)
- [ ] Error-based: make the engine throw with the payload inside the message

---

## Source in scope

- [ ] Router read, guard located, registration order checked
- [ ] Route outside the auth group found or ruled out
- [ ] Mass assignment on `role`, `tenant_id`, `price`, `balance`
- [ ] Raw query with string concatenation
- [ ] Secret in git history, tested for validity
- [ ] Test fixtures used to learn the object graph

---

## AI and agents

- [ ] Tool list obtained (prompt, bundle, OpenAPI, error trace)
- [ ] Tools called directly, bypassing the model
- [ ] Tool re-checks authorization on the caller
- [ ] Agent token compared with the user's token
- [ ] Injection reaches a tool with impact, not just text

---

## Supply chain and CI

- [ ] `pull_request_target` with PR head checkout
- [ ] `${{ github.event.* }}` inside a `run:` block
- [ ] Unpinned third-party action
- [ ] Preview deployment (`*.vercel.app`, `*.netlify.app`, `*.pages.dev`) reachable without auth
- [ ] Dependency name that exists internally and not publicly

---

## Before writing it up

- [ ] Reproduced from a clean state, twice
- [ ] Two accounts, both mine, victim object identified
- [ ] Impact as a sentence, not a class name
- [ ] Score checked against `references/20`
- [ ] `python tools/report_lint.py findings/<slug>/report.md --strict` passes
