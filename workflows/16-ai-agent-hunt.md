# Workflow 16 — Hunt an AI agent

For a product that has an agent: it calls tools, runs code, reads documents,
sends messages. The model is not the target. The **tools behind the model** are,
because they are ordinary endpoints that happen to have a language model in
front of them.

Time box: 90 minutes. Most of the value is in the first 30.

Reference: `references/15-ai-and-llm-surfaces.md` (agentic section).
Checklist: `checklists/ai-llm.md`.

---

## Step 0 — The standing check

```
Acme AI — surface age 5 (agent launched 2 weeks ago) — median payout 21 days — starting on the tool endpoints
```

An agent that launched recently has tools that were tested by the product team,
not by an attacker.

---

## Step 1 — Find the agent and its shape (10 min)

- The chat host: `chat.`, `ai.`, `assistant.`, `agent.`, `copilot.`
- The chat request: `POST /api/chat`, `/api/agent/run`, SSE or websocket
- The UI bundle: tool names, function schemas, endpoint paths
- `/openapi.json`, `/docs`, `/mcp`, `/.well-known/` on the agent host
- Error messages: force a bad tool call, read the trace

Write down three things:

1. Is the agent authenticated, and as whom?
2. What tools does it claim to have?
3. Does it act, or only answer?

If it only answers, use `references/15-ai-and-llm-surfaces.md` and stop here —
this workflow is for agents that act.

---

## Step 2 — Get the tool list (15 min)

The tool list is the attack surface, and it leaks more often than it should:

| Source | What to look for |
|---|---|
| System prompt | "You have access to the following tools…" — the 2025–2026 leak class |
| JS bundle | `tools:`, `functions:`, `tool_choice`, JSON schema objects |
| OpenAPI on the agent host | one path per tool, often unauthenticated |
| Error trace | "tool not found: get_customer" — the name is the hint |
| Behaviour | ask it to do something and watch which endpoint fires in the proxy |

Record each tool: name, parameters, and the endpoint it maps to.

---

## Step 3 — Call the tools directly (25 min)

This is the step that pays. Bypass the model.

```http
POST /api/agent/tools/get_customer HTTP/1.1
Host: ai.example.com
Cookie: <your session>

{"customer_id": "2002"}
```

Questions, in order:

1. Does it require your session at all?
2. Does it check that `2002` belongs to you?
3. Does it use the **agent's** credential instead of yours?
4. Does it accept parameters the UI never sends?

A tool that returns another customer's record is a BOLA. The report does not
mention prompt injection once — it is a plain authorization bug with a clean
request.

Use `tools/authz.py` if the tools are GET and take ids in the path; otherwise
hand-build the pair.

---

## Step 4 — Compare the agent's power to yours (15 min)

The confused-deputy check:

- Ask the agent to do something your own session cannot do.
- Compare the token the agent uses (visible in the proxy, or in a tool that
  returns its own context) with your session's scope.
- If the agent has a broader token, you have privilege escalation: a
  low-privilege user instructs a high-privilege deputy.

That is ASI03, and it is a clean report: "a standard user's agent session can
call the billing tool, which the standard user cannot call directly."

---

## Step 5 — Goal hijack, only with impact (15 min)

Prompt injection is only payable when it reaches a tool, a data store, or an
action.

| Injection point | Test | Payable when |
|---|---|---|
| A document you upload | Put instructions in the file the agent summarises | The agent then calls a tool with your arguments |
| A page the agent fetches | Instructions in the HTML it reads | Same |
| A ticket/email body | Instructions in text the agent processes | Same |
| Memory | Instructions persisted across sessions | They survive into another user's session |

Do not test by making the bot swear. Test by making the bot **act**.

Never send real emails or messages to third parties, and never poison a shared
corpus that real users read. Use your own uploaded document.

---

## Step 6 — Score honestly

| Shape | Severity |
|---|---|
| Tool returns another user's data, no auth check | High — BOLA |
| Agent token broader than the user's, exploitable by the user | High — privilege escalation |
| Prompt leak with internal hostnames, tool names, business rules | Medium — information disclosure |
| Injection that reaches a tool but only affects your own data | Low |
| Jailbreak, rudeness, hallucination | Not a security bug |

Say what was reachable and what was not. "The prompt leaked internal hostnames;
no data was reachable with it" is a Medium and a good report. Inflating it gets
closed and costs you the program's trust.

---

## Failure modes

- Attacking the model provider instead of the customer's integration.
- Reporting a jailbreak as RCE.
- Testing injection by observing text instead of tool calls.
- Sending a real message to a real person to prove impact. Never.
- Ignoring the boring tool list because the prompt injection looked exciting.
