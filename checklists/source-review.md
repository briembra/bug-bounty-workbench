# Source review checklist

For a program that hands over a repository. Reference:
`references/28-source-review.md`. Workflow: `workflows/15-source-review.md`.

---

## Map

- [ ] Framework and version identified
- [ ] Router located
- [ ] Auth middleware located
- [ ] Test suite located
- [ ] `git log --oneline -30` read — what changed recently
- [ ] `git log --all -S "auth\|permission\|role"` read — past fixes are past bugs

---

## Routes

- [ ] Full route table written to `routes.tsv`: method, path, file:line, guard, object
- [ ] Guard registration order checked — a route registered before `app.use(auth)` is unguarded
- [ ] Every router inclusion checked for `dependencies=` / middleware / `before_action`
- [ ] Routes outside the protected group listed separately
- [ ] Orphan routes (no UI, still registered) listed

---

## Authorization

- [ ] Every handler that takes an id has an ownership check — or is on the `missing` list
- [ ] Tenant filter present on every query that returns tenant data
- [ ] Role read from the database, not from the request body
- [ ] Mass assignment: `role`, `is_admin`, `tenant_id`, `price`, `balance` reachable from input?
- [ ] GraphQL field resolvers check ownership, not just the parent object
- [ ] Websocket message handler re-checks, not just the connect

---

## Sinks

- [ ] `eval`, `Function`, `exec`, `child_process`, `subprocess` with input
- [ ] `innerHTML`, `dangerouslySetInnerHTML`, `v-html`, `|safe`
- [ ] `urlopen`, `requests.get`, `fetch`, `http.Get` with a user-supplied URL
- [ ] `open`, `send_file`, `readFile`, `os.path.join` with input
- [ ] `pickle.loads`, `yaml.load`, `unserialize`, `ObjectInputStream`
- [ ] `render_template_string`, `Template(`, `new Function`
- [ ] Raw SQL: `execute(`, `query(`, `raw(`, `QueryRawUnsafe`
- [ ] `jwt.decode` without `algorithms=`

---

## Secrets

- [ ] `git log -p -S "api_key"` reviewed
- [ ] `git log -p -S "password"` reviewed
- [ ] Key patterns grepped: `AKIA`, `sk_live_`, `ghp_`, `xox[baprs]-`, `-----BEGIN`
- [ ] Each candidate secret **tested** against the provider, read-only
- [ ] Dead keys noted as notes, not reported as findings
- [ ] `.env.example` compared against committed config

---

## Tests and fixtures

- [ ] Test setup read — it shows the object graph and the roles
- [ ] Tests that assert 403 for another user mapped (where the check exists)
- [ ] Handlers with no such test flagged as candidates

---

## Proof

- [ ] Request built from the code path
- [ ] Run against the real target with two accounts
- [ ] File and line cited in the report
- [ ] Expected vs actual status stated
- [ ] Impact as a sentence

---

## Anti-patterns — do not report these

- [ ] Dependency CVE with no reachable path
- [ ] Weak hash on a non-security value
- [ ] The existence of an admin route
- [ ] A comment that says "TODO: validate" with no reachable path
- [ ] Debug mode on a host that is out of scope
