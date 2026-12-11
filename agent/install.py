#!/usr/bin/env python3
"""
One-time headroom setup for a team member's laptop.

  python3 install.py --server https://headroom.example.com --token TEAM_TOKEN --member priya
  python3 install.py ... --telemetry https://headroom.example.com:4318   # optional token/cost metrics
  python3 install.py --uninstall

What it does:
  1. Copies headroom_statusline.py to ~/.claude/
  2. Writes ~/.claude/headroom.json (server, token, your name)
  3. Sets Claude Code's statusLine in ~/.claude/settings.json (backs up the
     original; an existing status line keeps working, headroom is added after it)
  4. Optionally turns on Claude Code's built-in OpenTelemetry metrics
     (token counts and cost only - prompt logging stays OFF)
"""
import argparse
import json
import os
import re
import shutil
import sys
import time

CLAUDE_DIR = os.path.expanduser("~/.claude")
SETTINGS = os.path.join(CLAUDE_DIR, "settings.json")
SCRIPT_DST = os.path.join(CLAUDE_DIR, "headroom_statusline.py")
CONFIG = os.path.join(CLAUDE_DIR, "headroom.json")
HERE = os.path.dirname(os.path.abspath(__file__))
OTEL_KEYS = ["CLAUDE_CODE_ENABLE_TELEMETRY", "OTEL_METRICS_EXPORTER", "OTEL_LOGS_EXPORTER",
             "OTEL_EXPORTER_OTLP_PROTOCOL", "OTEL_EXPORTER_OTLP_ENDPOINT",
             "OTEL_EXPORTER_OTLP_HEADERS", "OTEL_METRIC_EXPORT_INTERVAL",
             "OTEL_RESOURCE_ATTRIBUTES"]


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def is_ours(cmd):
    return "headroom_statusline.py" in (cmd or "")


def install(a):
    if not re.match(r"^[a-z0-9][a-z0-9._-]{0,39}$", a.member):
        sys.exit("member name: lowercase letters, digits, . _ - only (e.g. priya)")
    os.makedirs(CLAUDE_DIR, exist_ok=True)
    shutil.copy(os.path.join(HERE, "headroom_statusline.py"), SCRIPT_DST)
    os.chmod(SCRIPT_DST, 0o755)

    settings = read_json(SETTINGS)
    if os.path.exists(SETTINGS):
        backup = f"{SETTINGS}.bak-{int(time.time())}"
        shutil.copy(SETTINGS, backup)
        print(f"Backed up settings to {backup}")

    old_cfg = read_json(CONFIG)
    chain = old_cfg.get("chain_command")
    current = (settings.get("statusLine") or {}).get("command")
    if current and not is_ours(current):
        chain = current  # keep their existing status line, show ours after it

    cfg = {"server": a.server.rstrip("/"), "token": a.token, "member": a.member}
    if chain:
        cfg["chain_command"] = chain
    write_json(CONFIG, cfg)
    os.chmod(CONFIG, 0o600)

    py = sys.executable or "python3"
    settings["statusLine"] = {"type": "command", "command": f'"{py}" "{SCRIPT_DST}"'}

    if a.telemetry:
        env = settings.setdefault("env", {})
        env.update({
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
            "OTEL_METRICS_EXPORTER": "otlp",
            "OTEL_LOGS_EXPORTER": "none",           # no event logs, metrics only
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_EXPORTER_OTLP_ENDPOINT": a.telemetry.rstrip("/"),
            "OTEL_EXPORTER_OTLP_HEADERS": f"Authorization=Bearer {a.token}",
            "OTEL_METRIC_EXPORT_INTERVAL": "60000",
            "OTEL_RESOURCE_ATTRIBUTES": f"headroom.member={a.member}",
        })
    write_json(SETTINGS, settings)

    print(f"\nDone. headroom is set up for '{a.member}'.")
    print("Restart Claude Code. After Claude's first reply you'll see your")
    print("5-hour and weekly usage at the bottom, and it will appear on the team dashboard.")


def uninstall():
    settings = read_json(SETTINGS)
    cfg = read_json(CONFIG)
    if is_ours((settings.get("statusLine") or {}).get("command")):
        if cfg.get("chain_command"):
            settings["statusLine"] = {"type": "command", "command": cfg["chain_command"]}
        else:
            settings.pop("statusLine", None)
    env = settings.get("env", {})
    if "headroom.member=" in env.get("OTEL_RESOURCE_ATTRIBUTES", ""):
        for k in OTEL_KEYS:
            env.pop(k, None)
    if not env:
        settings.pop("env", None)
    write_json(SETTINGS, settings)
    for p in (CONFIG, SCRIPT_DST, os.path.join(CLAUDE_DIR, ".headroom_last_sent")):
        if os.path.exists(p):
            os.remove(p)
    print("headroom removed. Restart Claude Code.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Set up headroom for Claude Code")
    ap.add_argument("--server", help="headroom server URL, e.g. https://headroom.example.com")
    ap.add_argument("--token", help="team token from your admin")
    ap.add_argument("--member", help="your short name, e.g. priya")
    ap.add_argument("--telemetry", help="optional OTLP endpoint, e.g. https://headroom.example.com:4318")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    if a.uninstall:
        uninstall()
    elif a.server and a.token and a.member:
        install(a)
    else:
        ap.error("--server, --token and --member are required")
