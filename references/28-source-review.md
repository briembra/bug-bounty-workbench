# 28 - Source code review for bounties

When a program hands you a repository, the clock is different. You are not
guessing at behaviour from responses; you are reading the decision. That is
faster and it is where the missing check is easiest to see — one route registered
outside the auth group is a whole bug, visible in one screen of code.

The trap is reading the code like a developer. You are not looking for quality.
You are looking for the four things that pay:

1. a route that reaches a handler without the guard its siblings have
2. a user-controlled value that reaches a dangerous sink
3. a secret that is still valid
4. a check that exists but can be skipped by a different input shape

Workflow: `workflows/15-source-review.md`. Checklist:
`checklists/source-review.md`.

---

## Step 0 — Get the map before the code

- `README`, `docs/`, `docker-compose.yml`, `.env.example`, `Makefile`,
  `package.json` / `pyproject.toml` / `go.mod` — what it is and what it needs.
- `git log --oneline -50` — what changed recently. Recent change is fresh surface.
- `git log --all --oneline -- '*auth*' '*permission*' '*role*'` — the security
  code has its own history, and its fixes are a list of bugs that existed.
- `grep -rn "TODO\|FIXME\|HACK\|XXX" --include=*.py --include=*.ts` — developers
  leave the map in comments, and "TODO: add permission check" is a finding.

---

## Step 1 — The route table

Find the router and write every route down. Then find the guard.

| Stack | Router | Guard |
|---|---|---|
| Rails | `config/routes.rb` | `before_action`, `authenticate_user!`, `authorize` |
| Django | `urls.py`, `urlpatterns` | `@login_required`, `permission_classes`, middleware |
| Express | `app.get/post`, `router.*` | `app.use(auth)`, per-route middleware |
| Next.js | `app/**/route.ts`, `pages/api/**` | `middleware.ts`, per-handler `getServerSession` |
| Spring | `@GetMapping`, `@RequestMapping` | `@PreAuthorize`, `SecurityFilterChain` |
| FastAPI | `@app.get`, `APIRouter` | `Depends(get_current_user)`, router `dependencies=` |
| Go | `mux.HandleFunc`, `r.Group` | middleware on the group |
| Laravel | `routes/web.php`, `routes/api.php` | `middleware('auth')`, `$this->authorize` |

**The finding is a route that is registered before or outside the guard.** Read
the registration order. In Express, `app.use(auth)` placed after a route
definition does not apply to that route. In FastAPI, a router included without
`dependencies=` has no guard. In Rails, a controller without `before_action`
inherits nothing.

Print the diff:

```bash
grep -rn "app.use\|router.use\|include_router\|middleware(" src/ | sort
```

Then for each route, ask: *who can call this?* If the answer requires reading
three files, the answer is probably "anyone".

---

## Step 2 — Authorization shape

The guard existing is not the guard working. Three shapes:

- **Object-level**: `if obj.owner_id != user.id: 403`. Look for it on every
  handler that takes an id. Missing on one handler is the bug.
- **Role-level**: `require_role("admin")`. Look for a role read from a
  user-controlled field.
- **Tenant-level**: `filter(tenant_id=user.tenant_id)`. Look for a query that
  forgot the filter, or takes `tenant_id` from the request.

Search patterns that find the holes:

```bash
# handlers that take an id and never compare it to the user
grep -rn "params\[:id\]\|req.params.id\|request.args.get('id')" src/
# mass assignment
grep -rn "\.update(\|\.create(\|Object.assign\|setattr(\|fill(" src/
# raw query building
grep -rn "execute(\|query(\|raw(\|Raw(\|QueryRawUnsafe" src/
```

---

## Step 3 — Sinks

For each sink, trace backwards to the input. If the path is one function call
from a request parameter, it is a finding. If it goes through a validator, read
the validator — the bug is usually the field the validator forgot.

| Sink | Class |
|---|---|
| `eval`, `Function(`, `exec`, `child_process` | RCE |
| `innerHTML`, `dangerouslySetInnerHTML`, `v-html`, `|safe` | XSS |
| `urlopen`, `requests.get`, `fetch`, `http.Client` with a user URL | SSRF |
| `open(`, `send_file`, `readFile`, `os.path.join` | path traversal / LFI |
| `pickle.loads`, `yaml.load` (unsafe), `unserialize`, `ObjectInputStream` | deserialisation |
| `render_template_string`, `Template(` | SSTI |
| `redirect(`, `res.redirect` | open redirect |
| `subprocess` with `shell=True` | command injection |
| `jwt.decode` without `algorithms=` | alg confusion |
| `crypto.createHash('md5')` on a password | weak hashing (usually not payable alone) |

---

## Step 4 — Secrets and config

```bash
git log -p -S "password" --all | head -200
git log -p -S "api_key" --all | head -200
grep -rn "AKIA\|sk_live_\|ghp_\|xox[baprs]-\|-----BEGIN" .
```

A secret is a finding when it is **still valid** and **grants access**. Test it
against the provider with a read-only call. A dead key in history is a note, not
a report.

`.env.example` is the map of what the real `.env` holds — check which of those
names appear in a committed config, a Docker image, or a JS bundle.

---

## Step 5 — Tests and fixtures

The test suite tells you the object graph and which ids belong to "another
user". That is the two-account setup, already written.

```bash
grep -rn "another\|other_user\|second_user\|victim" tests/ spec/ __tests__/
```

A test that asserts a 403 for another user is a map of where the check exists.
A handler with no such test is a candidate.

---

## Step 6 — Prove it against the running app

Code reading gives you a hypothesis. The report needs a request.

1. Build the request the code implies.
2. Run it against the real target with your two accounts.
3. If the code says it should be blocked and the app allows it, you have a
   finding — and a much better report, because you can cite the line.

Cite the file and line in the report. Triagers can verify a code path in ten
seconds; they cannot verify a claim about behaviour in ten seconds.

---

## Anti-patterns

- Reading for style. Prettier code has the same holes.
- Trusting a comment that says "validated upstream". Check upstream.
- Reporting a dependency CVE without a reachable path. Not payable.
- Reporting `md5` on a non-security value. Not a bug.
- Reporting the *existence* of an admin route. Only the bypass is a bug.

## What a source-code finding looks like

```
Route:      POST /api/v2/orgs/{org}/members/{member}/role
File:       src/routes/orgs.ts:88
Guard:      none — sibling routes use requireOrgMember(org)
Proof:      account A, member of org A, sets the role of a member of org B
Response:   200 {"ok":true}   (expected 403)
Impact:     any authenticated user can grant themselves admin in any org
```

That is a report a triager can verify in one minute. That is the whole game.
