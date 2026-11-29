---
description: Review a repository that is in scope — route table, guard order, sinks, secrets, then prove one against the running app.
argument-hint: <repo path or git URL> | <host with a repo in scope>
allowed-tools: Bash, Read, Write, Grep
---

# /bbw-source

For a program that hands over source. The goal is not to read the codebase; it is
to find the route without the guard in the first hour.
`references/28-source-review.md`, `workflows/15-source-review.md`,
`checklists/source-review.md`.

**Input:** `$ARGUMENTS` — a local path, a git URL, or a host whose program
includes source.

```
/bbw-source ~/src/acme-api
/bbw-source https://github.com/acme/api
```

---

## Step 0 — The two numbers

```
Acme — surface age 5 (repo pushed 4 days ago) — median payout 18 days — starting on the auth layer
```

`git log --oneline -20` is the first read. Recent commits are fresh surface.

## Step 1 — Shape (10 min)

```bash
ls; head -60 README.md
cat docker-compose.yml 2>/dev/null | head -60
cat .env.example 2>/dev/null
git log --oneline -30
git log --all --oneline -S "permission" -S "auth" | head -40
```

Four answers in `notes.md`: framework and version, where the router is, where the
auth middleware is, where the tests are.

## Step 2 — Route table and guard order (25 min)

```bash
grep -rn "app\.\(get\|post\|put\|patch\|delete\)\|router\.\(get\|post\|put\|patch\|delete\)" src/
grep -rn "@app\.\|@router\." src/
cat config/routes.rb 2>/dev/null
find . -path ./node_modules -prune -o -name "route.ts" -print
grep -rn "app.use\|router.use\|include_router\|before_action\|middleware(" src/ config/
```

Write `routes.tsv`: method, path, file:line, guard, object.

**The finding is a route registered before the guard, or in a router included
without it.** Order matters; intent does not.

## Step 3 — Authorization per route (20 min)

```bash
grep -rn "owner\|tenant\|org_id\|user_id\|account_id" src/ | grep -i "if\|where\|filter\|check"
```

Mark each route `checked` / `missing` / `unclear`. The `missing` list is the work.

## Step 4 — Sinks (20 min)

```bash
grep -rn "eval(\|exec(\|child_process\|subprocess\|shell=True" src/
grep -rn "innerHTML\|dangerouslySetInnerHTML\|v-html" src/
grep -rn "urlopen\|requests.get\|http.Get" src/ | grep -v test
grep -rn "open(\|send_file\|readFile\|os.path.join" src/
grep -rn "pickle.loads\|yaml.load\|unserialize\|ObjectInputStream" src/
grep -rn "render_template_string\|Template(\|new Function" src/
grep -rn "execute(\|query(\|raw(\|QueryRawUnsafe" src/
```

One step back to the input. A request parameter reaching a sink without a
validator is a finding.

## Step 5 — Secrets (10 min)

```bash
git log -p -S "api_key" --all | head -100
grep -rn "AKIA\|sk_live_\|ghp_\|xox[baprs]-\|-----BEGIN" .
```

A secret is a finding only when it is **valid** and **grants access**. Test
read-only, then report. A dead key is a note.

## Step 6 — Prove against the running app (15 min)

Code gives the hypothesis; the app gives the proof. Build the request the code
implies, run it with two accounts, cite file and line.

```
Route:  POST /api/v2/orgs/{org}/members/{member}/role
File:   src/routes/orgs.ts:88
Guard:  none — siblings use requireOrgMember(org)
Proof:  A sets a member of B's org to admin → 200 {"ok":true}
```

---

## Output shape

```
routes: 214   missing guard: 3
worst: POST /api/v2/orgs/{org}/members/{member}/role — src/routes/orgs.ts:88
proof: 200 {"ok":true} where siblings return 403
next: /bbw-score then /bbw-report
```

## Stop conditions

- Router and guard clean after 90 minutes → `dead — auth map clean`, next target.
- Only dependency CVEs with no reachable path → not payable, say so.
- Repo is out of scope or the license forbids it → stop before reading further.
