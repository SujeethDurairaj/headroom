#!/usr/bin/env python3
"""
headroom status line for Claude Code.

Shows your Claude plan usage in the Claude Code status bar and, in the
background, reports ONLY these numbers to your team's headroom server:
  - 5-hour limit used %, and when it resets
  - weekly limit used %, and when it resets
  - estimated cost of the current session
Never sent: prompts, code, file names, paths, repo names.

Config: ~/.claude/headroom.json
  {"server": "https://headroom.example.com", "token": "...", "member": "priya",
   "chain_command": "<your previous statusLine command, optional>"}
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime

VERSION = "1.0.0"
CONFIG = os.path.expanduser("~/.claude/headroom.json")
STAMP = os.path.expanduser("~/.claude/.headroom_last_sent")
MIN_INTERVAL = 60  # seconds between reports, unless numbers change


def load_config():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except Exception:
        return {}


def send(payload_json):
    """Runs in a detached child so Claude Code never waits on the network."""
    cfg = load_config()
    if not cfg.get("server") or not cfg.get("token"):
        return
    req = urllib.request.Request(
        cfg["server"].rstrip("/") + "/report",
        data=payload_json.encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["token"]},
        method="POST")
    try:
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass  # silent: a status line must never error


def fmt_reset(ts):
    if not ts:
        return ""
    try:
        dt = datetime.fromtimestamp(float(ts))
    except (TypeError, ValueError, OSError):
        return ""
    secs = float(ts) - time.time()
    if secs <= 0:
        return ""
    if secs < 24 * 3600:
        h, m = int(secs // 3600), int(secs % 3600 // 60)
        return f"{h}h{m:02d}m" if h else f"{m}m"
    return dt.strftime("%a %H:%M")


def maybe_report(cfg, data):
    rl = data.get("rate_limits") or {}
    if not (rl.get("five_hour") or rl.get("seven_day")):
        return
    payload = {
        "member": cfg.get("member", ""),
        "agent_version": VERSION,
        "rate_limits": {k: rl[k] for k in ("five_hour", "seven_day") if rl.get(k)},
        "session_cost_usd": (data.get("cost") or {}).get("total_cost_usd"),
    }
    sig = json.dumps(payload["rate_limits"], sort_keys=True)
    try:
        with open(STAMP) as f:
            last_t, last_sig = f.read().split("\n", 1)
        if time.time() - float(last_t) < MIN_INTERVAL and last_sig == sig:
            return
    except Exception:
        pass
    try:
        with open(STAMP, "w") as f:
            f.write(f"{time.time()}\n{sig}")
    except Exception:
        pass
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "--send", json.dumps(payload)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--send":
        return send(sys.argv[2])

    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except Exception:
        data = {}
    cfg = load_config()

    parts = []
    chain = cfg.get("chain_command")
    if chain:
        try:
            out = subprocess.run(chain, shell=True, input=raw, capture_output=True,
                                 text=True, timeout=2).stdout.strip()
            if out:
                parts.append(out)
        except Exception:
            pass

    rl = data.get("rate_limits") or {}
    bits = []
    for key, label in (("five_hour", "5h"), ("seven_day", "week")):
        w = rl.get(key)
        if w and w.get("used_percentage") is not None:
            r = fmt_reset(w.get("resets_at"))
            bits.append(f"{label} {float(w['used_percentage']):.0f}%" + (f" (resets {r})" if r else ""))
    if bits:
        parts.append(" | ".join(bits))
    elif not parts:
        model = (data.get("model") or {}).get("display_name", "")
        parts.append(f"{model} | headroom: waiting for first reply" if model else "headroom")
    print("  ".join(parts))

    if cfg.get("member"):
        maybe_report(cfg, data)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("headroom")
