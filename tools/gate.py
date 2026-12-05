#!/usr/bin/env python3
"""The pre-flight gate: check a target or a command before it runs.

usage:
    python tools/gate.py check https://api.example.com/v1/orders --scope scope.json
    python tools/gate.py check app.example.com --scope scope.json --no-dns
    python tools/gate.py argv "curl -s https://app.example.com/x" --rules gate.json
    python tools/gate.py argv "nmap -sV app.example.com" --rules gate.json --default ask

check  answers one question: is this URL or host inside the declared scope? It
       matches against scope.json (as produced by tools/scope.py), applies the
       exclusion list, resolves DNS, and flags private/link-local answers.

argv   answers a different question: may this command run? Rules are argv
       prefixes, not substrings. `["git","push"]` matches `git push --force` but
       not `git -C /repo push`, and it never matches a pipeline, a redirect, a
       subshell, a wrapper (env, sudo, xargs, sh -c) or a command substitution -
       those inherit no allow. A small built-in deny list always applies.

Exit codes: 0 allow, 3 ask (a human has to decide), 4 deny.

Standard library only.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import shlex
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

ALLOW, ASK, DENY = 0, 3, 4

COMPOUND = re.compile(r"[|;&\n`]|\$\(|>>?|<<")
WRAPPERS = {"env", "sudo", "doas", "xargs", "nice", "nohup", "timeout", "stdbuf",
            "command", "builtin", "exec", "time", "watch", "find", "sh", "bash",
            "zsh", "dash", "pwsh", "powershell", "cmd"}

# Always denied, whatever the rules say. These stop a target or your own box.
BUILTIN_DENY = [
    (r"\brm\s+(-[a-z]*[rf][a-z]*\s+)+(/|~|\$HOME|C:\\)", "destructive delete"),
    (r"\bmkfs(\.\w+)?\b", "filesystem format"),
    (r"\bdd\b.*\bof=/dev/(sd|nvme|hd|vd)", "raw disk write"),
    (r"\b(shutdown|reboot|halt|poweroff)\b", "host shutdown"),
    (r"\b(DROP|TRUNCATE)\s+(DATABASE|TABLE)\b", "destructive SQL"),
    (r"\bDELETE\s+FROM\s+\w+\s*(;|$)", "DELETE without WHERE"),
    (r"\b(format\s+[a-z]:|del\s+/[fsq].*[a-z]:)", "windows destructive delete"),
    (r":\(\)\s*\{.*\};\s*:", "fork bomb"),
    (r">\s*/dev/(sd|nvme|hd|vd)", "redirect to block device"),
]


class Decision:
    def __init__(self, action: int, reason: str, detail: str = "") -> None:
        self.action = action
        self.reason = reason
        self.detail = detail

    @property
    def word(self) -> str:
        return {ALLOW: "allow", ASK: "ask", DENY: "deny"}[self.action]

    def __str__(self) -> str:
        line = f"{self.word}: {self.reason}"
        return line + (f" | {self.detail}" if self.detail else "")


def load_json(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"error: {path} not found (run tools/scope.py first)", file=sys.stderr)
        raise SystemExit(2)
    except json.JSONDecodeError as exc:
        print(f"error: {path} is not valid JSON: {exc}", file=sys.stderr)
        raise SystemExit(2)


# --- URL / host scope ---------------------------------------------------------

def normalize(target: str) -> tuple[str, str, int | None]:
    """Return (host, scheme, port) for a URL or a bare host."""
    target = target.strip()
    if "://" not in target:
        target = "https://" + target
    parts = urlsplit(target)
    host = (parts.hostname or "").strip().lower().rstrip(".")
    return host, (parts.scheme or "https").lower(), parts.port


def host_matches(pattern: str, host: str) -> bool:
    pattern = pattern.strip().lower().rstrip(".")
    if pattern.startswith("https://") or pattern.startswith("http://"):
        pattern = normalize(pattern)[0]
    if pattern.startswith("*."):
        apex = pattern[2:]
        # A wildcard covers subdomains only. `*.example.com` is not example.com.
        return host.endswith("." + apex)
    if pattern.startswith("."):
        return host == pattern[1:] or host.endswith(pattern)
    return host == pattern


def ip_in_scope(host: str, scope: dict) -> bool | None:
    """True/False when the host is an IP and the scope carries IPs, else None."""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return None
    for entry in scope.get("ips", []):
        try:
            if "/" in entry:
                if addr in ipaddress.ip_network(entry, strict=False):
                    return True
            elif addr == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def is_private(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return (addr.is_private or addr.is_loopback or addr.is_link_local
            or addr.is_reserved or addr.is_multicast)


def check(target: str, scope: dict, do_dns: bool = True,
          allow_private: bool = False) -> Decision:
    host, scheme, _ = normalize(target)
    if not host:
        return Decision(DENY, "no host in target", target)
    if scheme not in ("http", "https"):
        return Decision(DENY, f"scheme {scheme} is out of tests", target)

    for entry in scope.get("excluded", []):
        if host_matches(entry, host):
            return Decision(DENY, f"excluded by scope: {entry}", target)

    in_ips = ip_in_scope(host, scope)
    if in_ips is True:
        matched = "ip in scope"
    elif in_ips is False and re.fullmatch(r"[0-9a-f:.]+", host):
        return Decision(DENY, "ip not in scope", target)
    else:
        hit = None
        for bucket in ("hosts", "urls", "wildcards"):
            for entry in scope.get(bucket, []):
                if host_matches(entry, host):
                    hit = f"{bucket[:-1]}: {entry}"
                    break
            if hit:
                break
        if not hit:
            return Decision(DENY, "host is not in scope", host)
        matched = hit

    if not do_dns:
        return Decision(ALLOW, matched, f"{host} (dns skipped)")

    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        return Decision(DENY, "does not resolve", f"{host}: {exc}")
    ips = sorted({info[4][0] for info in infos})
    private = [ip for ip in ips if is_private(ip)]
    if private and not allow_private:
        return Decision(ASK, "resolves to a private or link-local address",
                        f"{host} -> {', '.join(private)}; use --allow-private for a lab target")
    return Decision(ALLOW, matched, f"{host} -> {', '.join(ips)}")


# --- command gate -------------------------------------------------------------

def tokenize(command: str) -> list[str] | None:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return None


def leading_positional(tokens: list[str]) -> list[str]:
    """The prefix a rule is compared against: leading tokens, flags skipped."""
    out: list[str] = []
    for tok in tokens:
        if tok.startswith("-") or "=" in tok and tok.split("=", 1)[0].startswith("-"):
            continue
        out.append(tok)
    return out


def builtin_deny(command: str) -> str | None:
    for pattern, label in BUILTIN_DENY:
        if re.search(pattern, command, re.I):
            return label
    return None


def check_argv(command: str, rules: list[dict], default: str = "allow") -> Decision:
    command = command.strip()
    if not command:
        return Decision(DENY, "empty command")
    deny = builtin_deny(command)
    if deny:
        return Decision(DENY, f"built-in deny: {deny}", command)
    if COMPOUND.search(command):
        return Decision(ASK, "compound command (pipe, redirect, subshell or substitution)",
                        "run it as one simple command, or approve it by hand")
    tokens = tokenize(command)
    if not tokens:
        return Decision(ASK, "could not parse the command line", command)
    if tokens[0] in WRAPPERS:
        return Decision(ASK, f"wrapper or shell: {tokens[0]}", "wrappers do not inherit an allow")
    prefix = leading_positional(tokens)

    best = None
    for rule in rules:
        match = [str(t) for t in rule.get("match", [])]
        action = rule.get("action", "ask")
        if not match:
            continue
        if prefix[:len(match)] == match:
            best = Decision({"allow": ALLOW, "ask": ASK, "deny": DENY}.get(action, ASK),
                            f"rule {match} -> {action}", command)
            if action == "deny":
                return best
    if best:
        return best
    return Decision({"allow": ALLOW, "ask": ASK, "deny": DENY}.get(default, ASK),
                    f"no rule matched (default {default})", command)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Pre-flight scope and command gate")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="is this URL or host in scope?")
    p_check.add_argument("target")
    p_check.add_argument("--scope", required=True)
    p_check.add_argument("--no-dns", action="store_true")
    p_check.add_argument("--allow-private", action="store_true",
                         help="permit a target that resolves into private space (lab only)")

    p_argv = sub.add_parser("argv", help="may this command run?")
    p_argv.add_argument("command")
    p_argv.add_argument("--rules")
    p_argv.add_argument("--default", choices=("allow", "ask", "deny"), default="allow")

    args = ap.parse_args(argv)
    if args.cmd == "check":
        decision = check(args.target, load_json(args.scope),
                         do_dns=not args.no_dns, allow_private=args.allow_private)
    else:
        rules = load_json(args.rules).get("rules", []) if args.rules else []
        decision = check_argv(args.command, rules, args.default)
    print(decision)
    return decision.action


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
