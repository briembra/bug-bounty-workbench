# 31 - Governed requests: gate, pace, capture, verify, retest

Three things go wrong with automated requests on a bounty program, and all three
are self-inflicted:

1. You hit an asset that was never in scope because a redirect sent you there.
2. You hammer a host until it is noise, and the program notices before you find
   anything.
3. You cannot reproduce the finding a week later, because the capture was a
   screenshot of a Burp tab.

`tools/gate.py`, `tools/send.py` and `tools/recheck.py` exist to make each of those
impossible rather than unlikely. `references/19-evidence-and-reproduction.md` is
the *contract* for what evidence looks like; this page is the *machinery* that
produces it.

---

## The gate

Two different questions, one tool.

### Question 1: is this target in scope?

```bash
python tools/gate.py check https://api.example.com/v1/orders/42 --scope scope.json
```

`scope.json` is the output of `tools/scope.py`. The check applies, in order:

1. **Scheme** — `http`/`https` only. Anything else is a deny, not a warning.
2. **Exclusions** — checked before inclusions, so an excluded subdomain stays
   excluded even when it matches a wildcard.
3. **IP scope** — an IP literal is checked against `ips` (CIDR aware). An IP that
   is not listed is denied; it does not fall through to the host lists.
4. **Host match** — `hosts`, `urls` (host part), then `wildcards`.
5. **DNS** — resolution failure is a deny. A name that answers into private,
   loopback, link-local, reserved or multicast space is an **ask**, not an allow.

Wildcard semantics, spelled out because they are the most common scope mistake:

| Pattern | Matches | Does not match |
|---|---|---|
| `example.com` | `example.com` | `api.example.com` |
| `*.example.com` | `api.example.com`, `a.b.example.com` | `example.com` (the apex) |
| `.example.com` | `example.com` and every subdomain | another domain |
| `https://portal.example.com/app` | `portal.example.com` | a neighbouring domain |

The apex rule is deliberate. `*.example.com` covers subdomains only; if the apex is
in scope the program lists it. Guessing that "the wildcard obviously includes the
apex" is how people test out of scope.

Exit codes: `0` allow, `3` ask, `4` deny. Shell-friendly, so a wrapper script can
refuse to run on non-zero.

`--no-dns` skips resolution (offline work, or when the DNS is poisoned by a
split-horizon setup you already understand). `--allow-private` is for a lab target
only; it turns the private-address ask into an allow.

### Question 2: may this command run?

```bash
python tools/gate.py argv "nmap -sV api.example.com" --rules gate.json
```

Rules are **argv prefixes**, not substrings:

```json
{"rules": [
  {"match": ["nmap"],              "action": "allow"},
  {"match": ["curl"],              "action": "allow"},
  {"match": ["sqlmap"],            "action": "ask"},
  {"match": ["git", "push"],       "action": "ask"},
  {"match": ["msfconsole"],        "action": "deny"}
]}
```

- `["git","push"]` matches `git push --force` and does **not** match
  `git -C /repo push`. That is the point: the prefix is the command, not the
  leading flags. If you need the flag form allowed, write the rule for it.
- Leading flags are skipped when comparing, so `curl -s https://x` matches
  `["curl"]`.
- A rule with `action: "deny"` short-circuits; nothing later can re-allow it.
- No match falls back to `--default`, which is `allow`. **On an engagement, set
  `--default ask`.** The default-allow is for a trusted local toolbox.

Refused without a rule, always:

| Shape | Why |
|---|---|
| `a \| b`, `a && b`, `a ; b`, `$(...)`, backticks | compounds hide a second command |
| `> file`, `>> file`, `<< heredoc` | the redirect target is not gated |
| `sudo`, `env`, `xargs`, `sh -c`, `cmd /c`, `powershell` | wrappers do not inherit an allow |
| `rm -rf /`, `mkfs`, `dd of=/dev/sda`, `shutdown`, `DROP DATABASE`, `DELETE FROM` without `WHERE` | built-in deny list |
| fork bomb | built-in deny list |

A built-in deny is not overridable by a rule. If you need one of those, you do not
need a gate; you need a different plan.

---

## Noise

Programs publish rate limits; many do not. Both cases get the same treatment: a
per-host token bucket, because the limit you were told about is usually the one
that gets enforced after someone else already tripped it.

| Profile | Rate | Burst | Jitter | Use |
|---|---|---|---|---|
| `quiet` (default) | 2/s | 4 | 0–0.25 s | live bounty, anything with a WAF |
| `balanced` | 5/s | 10 | 0–0.12 s | a test instance you own |
| `aggressive` | 20/s | 40 | 0–0.05 s | never on a shared target |

State lives in `.bbw/noise.json` and is keyed by host, so separate `send.py`
invocations share one bucket instead of each starting fresh. That is the whole
reason it is a file: a loop of shell calls is still one client.

`429` and `503` on `GET`/`HEAD` back off, honouring `Retry-After` when it is a
number and doubling otherwise, capped at 30 s and `--retries`. On `POST` there is
no retry — a duplicate write is a bug you caused, not one you found.

Add `.bbw/` to `.gitignore`. It is client state.

---

## One request, four steps

```bash
python tools/send.py GET https://api.example.com/v1/orders/42 \
    --scope scope.json --finding orders-bola --quote "victim@example.com"
```

1. **gate** — `gate.py check` on the URL. Out of scope returns `4` and sends
   nothing. Loopback without `--scope` is the only exemption, and it exists so the
   tool can be tested offline.
2. **pace** — one token from the host bucket, then jitter.
3. **send** — no redirect is followed. A `3xx` is reported, the `Location` is
   gated, and you decide whether to send a second request. `DELETE`, `PUT` and
   `PATCH` need `--allow-write`; a state change should never be one typo away.
4. **record** — both halves land on disk with hashes.

```bash
python tools/send.py POST https://app.example.com/api/login \
    --json '{"u":"t","p":"t"}' --header "X-Tenant: acme" --finding login \
    --scope scope.json
python tools/send.py GET https://app.example.com/x --scope scope.json \
    --allow-private --no-redact --profile quiet --dry-run
```

`--data @file` and `--json @file` read the body from disk, so an awkward payload
does not have to survive shell quoting. `--form k=v` repeats.

`--dry-run` prints what would be sent and exits — useful for checking that the gate
and the header set are what you think before a write.

---

## What lands on disk

```
findings/<slug>/
  001-request.http        # what was sent, secrets redacted
  001-response.http       # what came back, secrets redacted
  001-request.replay      # unredacted JSON, for recheck.py only
  capture.jsonl           # one line per capture, with sha256s
  quote.txt               # strings that must appear in the response
```

`capture.jsonl` entry:

```json
{"index": 1, "method": "GET", "url": "https://api.example.com/v1/orders/42",
 "status": 200, "request_sha256": "…", "response_sha256": "…",
 "body_sha256": "…", "request_bytes": 0, "response_bytes": 742,
 "captured": "2026-12-05T14:24:54Z"}
```

Three hashes, three jobs:

- `request_sha256` / `response_sha256` — tamper detection on the saved `.http`
  files. If someone edits a capture to make it look better, `verify` says so.
- `body_sha256` — the comparison point for `recheck.py`. Status alone is too weak:
  a `200` that no longer carries the data is a fix, not a finding.

Redaction covers `Cookie`, `Set-Cookie`, `Authorization`, `Proxy-Authorization`,
`X-Api-Key`, `Api-Key`, `X-Auth-Token`, `X-Csrf-Token`, `X-Xsrf-Token` on **both**
halves. The value becomes `<redacted sha256:… len=…>`, which keeps the proof that a
credential was present and that it changed, without keeping the credential.
`--no-redact` keeps the original in the saved copy and is for a local lab only.
`--no-replay` skips the unredacted replay file — do that when you do not intend to
re-run the finding from this machine.

`--quote` is the strongest cheap control. Pass a string that only exists if the bug
is real — the victim's address, a marker you planted, a value from the other
account. If the response does not literally contain it, the finding does not exist.

---

## Verification levels

Run `send.py verify` before writing a single line of the report.

```bash
python tools/send.py verify orders-bola
```

| Level | Check | Means |
|---|---|---|
| `unverified` | no capture, half a pair, or a hash mismatch | the evidence was edited or lost |
| `unverified` | status `401`/`403` (unless `--allow-auth-wall`) | an auth wall is closed, not a finding |
| `unverified` | a quote is missing from the bodies | the claim is not in the evidence |
| `verified` | pairs intact, hashes match, every quote present | safe to write up |

`verify.json` is written next to the capture, so the state travels with the case:

```json
{"finding": "orders-bola", "state": "verified", "pairs": 3, "quotes": 2,
 "problems": [], "checked": "2026-12-05T14:24:54Z"}
```

`--allow-auth-wall` exists for the captures where the closed response *is* the
point: a comparison set showing role B denied, or the "before" half of a fix. It is
not a way to pass a 403 off as a finding.

What `verify` cannot do: tell you the bug is a bug. It checks that the evidence
matches the claim. The claim is still yours (`references/19-evidence-and-reproduction.md`).

---

## Retest

Endpoints get hardened. A claim that was true on Tuesday is a retraction on
Thursday, and a program that fixes before you report owes you nothing.

```bash
python tools/recheck.py orders-bola --scope scope.json --profile quiet
```

It replays every `*-request.replay` in the folder through the same gate and the
same bucket, then compares against `capture.jsonl`:

| Verdict | Condition | Do |
|---|---|---|
| `still reproducible` | same status, same body hash | report now |
| `fixed` | was 2xx, now `401`/`403`/`404`/`410` | drop it, or report as fixed-if-you-were-first |
| `changed` | anything else moved | read the diff before writing |
| `cannot confirm` | gate denied, no replay file, network error | do not report until re-run |

Exit codes: `0` for `still reproducible`/`changed`, `1` for `fixed`/`cannot
confirm`. `recheck.json` holds the per-pair detail and one line is appended to
`notes.md`, so the history is visible without opening the folder.

A `changed` verdict is the most interesting one and the easiest to misread:

- Body changed but status did not — the field was renamed, the object moved, or
  the data is now redacted. Re-read the response; sometimes the bug got *worse*.
- Status moved to `500` — your input now breaks the handler. That is a different
  finding, not the same one.
- Status moved to `200` with a different body — you may be looking at another
  user's data, which is a scope problem in your own test account, not a fix.

Never report from `recheck.json` alone. Re-read the captured pair.

---

## The working loop

```bash
# once per engagement
python tools/scope.py --file scope.txt -o scope.json
python tools/graph.py init
printf '{"rules":[{"match":["curl"],"action":"allow"},{"match":["sqlmap"],"action":"ask"}]}\n' > gate.json

# per intent
python tools/gate.py check https://api.example.com/x --scope scope.json
python tools/send.py GET https://api.example.com/x --scope scope.json \
    --finding <slug> --quote "<proof string>"
python tools/send.py verify <slug>
python tools/recheck.py <slug> --scope scope.json
python tools/graph.py node set <intent> --status done --body "<what happened>"
```

Five commands, one intent, evidence that survives a week and a triager.

---

## Failure table

| Message | Cause | Fix |
|---|---|---|
| `deny: host is not in scope` | not listed, or listed only as the apex of a wildcard | re-read the program page; add the apex explicitly if it is in scope |
| `deny: excluded by scope` | exclusion matched first | stop, the exclusion wins over every inclusion |
| `ask: resolves to a private or link-local address` | internal target or DNS rebinding | confirm with the program; `--allow-private` only for a lab |
| `deny: no --scope given and the host is not loopback` | forgot the scope file | `--scope scope.json` |
| `ask: compound command` | pipe/redirect/subshell | run the parts separately |
| `ask: wrapper or shell` | `sudo`/`env`/`sh -c` | drop the wrapper |
| `deny: DELETE can change state` | write method without the flag | add `--allow-write` if intended |
| `deny: redirect leaves scope` | a `3xx` pointed out of scope | do not follow; tell the program if the redirect is the bug |
| `unverified: status 403 - an auth wall is closed` | you captured the denial | you have a comparison, not a finding |
| `unverified: quote not found verbatim` | the response changed or the quote is wrong | re-read the body; fix the quote or the claim |
| `cannot confirm: no replay files` | captured with `--no-replay` | re-capture with replay on if you intend to retest |
| `cannot confirm: request failed` | host down, DNS, TLS | re-run; if it persists, note it and move the intent to `blocked` |

---

## Boundaries

- This is a capture and pacing tool, not a scanner. There is no crawl, no fuzz, no
  payload list. `tools/probe.py` and `tools/har.py` do surface discovery; this
  sends the requests you decided on.
- The gate is a guardrail, not a permission slip. Authorization comes from the
  program page (`AGENTS.md` §1), not from a tool returning `0`.
- No `POST` retry, ever. A duplicated write is out of scope action on a real user
  object.
- Write methods need an explicit flag even inside scope. If the finding needs the
  write to be proven, it is a write finding and it gets a distinct slug, so the
  read evidence is never mixed with it.
