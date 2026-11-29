# Workflow 15 — Source code review pass

For a program that hands you a repository. The goal is not to read the codebase;
it is to find the one route without the guard, in the first hour.

Time box: 90 minutes. First hour on the route table and the guard. If the map is
clean, you have a strong negative and you leave.

Reference: `references/28-source-review.md`. Checklist:
`checklists/source-review.md`.

---

## Step 0 — The standing check

```
Acme — surface age 5 (repo pushed 4 days ago) — median payout 18 days — starting on the auth layer
```

Fresh commits are fresh surface. `git log --oneline -20` is the first read.

---

## Step 1 — Shape of the app (10 min)

```bash
ls; cat README.md | head -60
cat docker-compose.yml 2>/dev/null | head -60
cat .env.example 2>/dev/null
git log --oneline -30
```

Answer four questions in `notes.md`:

1. What framework, what version?
2. Where is the router?
3. Where is the auth middleware?
4. Where are the tests?

---

## Step 2 — The route table and the guard (25 min)

Build `routes.tsv`: method, path, file:line, guard, object.

```bash
# Express
grep -rn "app\.\(get\|post\|put\|patch\|delete\)\|router\.\(get\|post\|put\|patch\|delete\)" src/
# FastAPI
grep -rn "@app\.\|@router\." src/
# Rails
cat config/routes.rb
# Next.js
find . -path ./node_modules -prune -o -name "route.ts" -print
```

Then find where the guard is applied and its **order**:

```bash
grep -rn "app.use\|router.use\|include_router\|before_action\|middleware(" src/ config/
```

**The finding is a route registered before the guard, or in a router included
without it.** Read the registration order, not the intent.

---

## Step 3 — Authorization shape per route (20 min)

For every route that takes an id, find the ownership check.

```bash
grep -rn "owner\|tenant\|org_id\|user_id\|account_id" src/ | grep -i "if\|where\|filter\|check"
```

Mark each route: `checked`, `missing`, `unclear`. The `missing` list is the
work.

---

## Step 4 — Sinks (20 min)

```bash
grep -rn "eval(\|exec(\|child_process\|subprocess\|shell=True" src/
grep -rn "innerHTML\|dangerouslySetInnerHTML\|v-html" src/
grep -rn "urlopen\|requests.get\|fetch(\|http.Get" src/ | grep -v "test"
grep -rn "open(\|send_file\|readFile\|os.path.join" src/
grep -rn "pickle.loads\|yaml.load\|unserialize\|ObjectInputStream" src/
grep -rn "render_template_string\|Template(\|new Function" src/
grep -rn "execute(\|query(\|raw(\|QueryRawUnsafe" src/
```

For each hit, trace one step back. If a request parameter reaches it without a
validator, write the request.

---

## Step 5 — Secrets (10 min)

```bash
git log -p -S "api_key" --all | head -100
git log -p -S "password" --all | head -100
grep -rn "AKIA\|sk_live_\|ghp_\|xox[baprs]-\|-----BEGIN" .
```

A secret is a finding only when it is valid and grants access. Test read-only,
then report.

---

## Step 6 — Prove it (15 min)

Code gives the hypothesis; the running app gives the proof. Build the request the
code implies, run it with two accounts, and cite the file and line in the report.

```
Route:    POST /api/v2/orgs/{org}/members/{member}/role
File:     src/routes/orgs.ts:88
Guard:    none — siblings use requireOrgMember(org)
Proof:    A sets the role of a member of B's org → 200 {"ok":true}
```

That is a report a triager verifies in a minute.

---

## Failure modes

- Reading for style instead of for the guard.
- Trusting `// validated upstream` without checking upstream.
- Reporting a dependency CVE with no reachable path.
- Reporting an admin route exists. Only the bypass is a bug.
- Reading the whole repo. The router and the middleware group are the map; the
  rest is detail you fetch on demand.
