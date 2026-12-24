#!/usr/bin/env python3
"""Configurable AtomGit dashboard agent runner (for GitHub Actions).

Reuses agent_probe.py's browser helpers to:
  - list cloud conversations        (task=sessions)
  - list models of current agent    (task=models)
  - open a FIXED conversation link, (optionally) pick agent+model,
    send a prompt and capture reply (task=send)   <-- "which conversation / which model"

No local persistence: conversations live server-side; we just carry the cookie
and open  https://atomgit.com/dashboard?session=<id>  to continue.

Config via env (or CLI args, args win):
  WEB_TASK      sessions | models | send     (default: send)
  WEB_AGENT     atomcode | codearts          (optional)
  WEB_MODEL     model name                   (optional; blank = keep current)
  WEB_SESSION   session id (uuid) or full URL(optional; blank = new conversation)
  WEB_PROMPT    message text
  WEB_TIMEOUT   seconds for reply wait       (default 180)
  ATOMGIT_COOKIE  semicolon cookie string (from secret); or pass --cookie-file

Records each run to runs/YYYY-MM.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import agent_probe as ap

TZ_CN = timezone(timedelta(hours=8))
OUT_DIR = "runs"
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def log(*a):
    print("[atomcode-web]", *a, file=sys.stderr, flush=True)


def load_netscape_cookie(path: str) -> str:
    pairs = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line.strip():
                continue
            if line.startswith("#HttpOnly_"):
                parts = line[len("#HttpOnly_"):].split()
            elif line.startswith("#"):
                continue
            else:
                parts = line.split()
            if len(parts) >= 7:
                pairs.append("%s=%s" % (parts[5], parts[6]))
    return "; ".join(pairs)


def record(rec: dict) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, datetime.now(TZ_CN).strftime("%Y-%m") + ".jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return path


def chat_text(pg) -> str:
    el = pg.locator(".ac-chat-body").first
    if el.count():
        try:
            return el.inner_text()
        except Exception:  # noqa: BLE001
            pass
    return ap.body_text(pg)


def select_model(pg, model: str) -> str:
    """Click the composer model dropdown and pick `model`."""
    if not model:
        return "unchanged"
    trig = pg.locator(".ac-composer-select-trigger").first
    if not trig.count():
        return "no-trigger"
    before = ap.body_text(pg)
    trig.click(timeout=8000)
    pg.wait_for_timeout(1500)
    # option may render as a menu item containing the exact model text
    opt = pg.locator(f"text={model}").first
    if opt.count():
        try:
            opt.click(timeout=6000)
            pg.wait_for_timeout(1500)
            return "selected:%s" % model
        except Exception as exc:  # noqa: BLE001
            pg.keyboard.press("Escape")
            return "click-failed:%s" % exc
    pg.keyboard.press("Escape")
    after = ap.body_text(pg)
    added = [ln.strip() for ln in after.split("\n") if ln.strip() and ln.strip() not in before]
    return "not-found (options: %s)" % added[:12]


def send_and_capture(pg, prompt: str, *, wait_s: int = 180) -> dict:
    box = pg.locator("textarea, [contenteditable='true']").first
    box.click()
    box.type(prompt)
    before = chat_text(pg)
    pg.keyboard.press("Enter")

    last = before
    started = time.time()
    last_change = started
    while time.time() - started < wait_s:
        pg.wait_for_timeout(2000)
        cur = chat_text(pg)
        if cur != last:
            last = cur
            last_change = time.time()
        else:
            quiet = time.time() - last_change
            waited = time.time() - started
            if len(cur) > len(before) and waited > 14 and quiet > 6:
                break
    elapsed = int(time.time() - started)

    after = last
    if after.startswith(before):
        suffix = after[len(before):]
    else:
        bset = set(before.splitlines())
        suffix = "\n".join(l for l in after.splitlines() if l.strip() and l not in bset)
    # clean: drop timestamps and the echoed user prompt
    keep = []
    for ln in suffix.splitlines():
        s = ln.strip()
        if not s:
            continue
        if TS_RE.match(s):
            continue
        if s == prompt.strip():
            continue
        if ("轮 ·" in s) or ("上下文已使用" in s) or re.match(r"^\d+%\s*·", s):
            continue
        keep.append(s)
    reply = "\n".join(keep).strip()
    return {"reply": reply, "elapsed": elapsed, "grown": bool(after != before),
            "before_len": len(before), "after_len": len(after)}


def resolve_session_url(session: str) -> str | None:
    if not session:
        return None
    if session.startswith("http"):
        return session
    return "%s?session=%s" % (ap.DASHBOARD, session)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--task", default=os.environ.get("WEB_TASK", "send"),
                   choices=["sessions", "models", "send"])
    p.add_argument("--agent", default=os.environ.get("WEB_AGENT", ""),
                   choices=["", "atomcode", "codearts"])
    p.add_argument("--model", default=os.environ.get("WEB_MODEL", ""))
    p.add_argument("--session", default=os.environ.get("WEB_SESSION", ""))
    p.add_argument("--prompt", default=os.environ.get("WEB_PROMPT", ""))
    p.add_argument("--timeout", type=int, default=int(os.environ.get("WEB_TIMEOUT", "180")))
    p.add_argument("--cookie-file", default=os.environ.get("ATOMGIT_COOKIE_FILE", ""))
    args = p.parse_args()

    if args.cookie_file and not os.environ.get("ATOMGIT_COOKIE"):
        os.environ["ATOMGIT_COOKIE"] = load_netscape_cookie(args.cookie_file)
    if not os.environ.get("ATOMGIT_COOKIE"):
        record({"task": args.task, "ok": False, "result": "CONFIG_ERROR",
                "message": "ATOMGIT_COOKIE missing"})
        print(json.dumps({"task": args.task, "ok": False, "result": "CONFIG_ERROR"}))
        return 2

    from playwright.sync_api import sync_playwright

    out = {"task": args.task, "ok": True}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx, pg = ap.open_dashboard(browser)
            agent_now = None
            try:
                agent_now = ap.current_agent(pg)
            except Exception:  # noqa: BLE001
                pass

            if args.task == "sessions":
                data = ap.list_sessions(pg)
                out["total"] = data.get("total")
                out["sessions"] = [
                    {"session_id": s["session_id"], "agent": s.get("agent_source") or s.get("agent"),
                     "title": (s.get("title") or "")[:60], "last_active": s.get("last_active_time") or s.get("last_active")}
                    for s in data.get("sessions", [])
                ]

            elif args.task == "models":
                if args.agent:
                    out["agent_now"] = ap.switch_agent(pg, args.agent)
                else:
                    out["agent_now"] = agent_now
                out["models"] = ap.list_models(pg)

            elif args.task == "send":
                url = resolve_session_url(args.session)
                if url:
                    pg.goto(url, wait_until="domcontentloaded", timeout=60000)
                    pg.wait_for_timeout(6000)
                    new_sid = args.session.split("session=")[-1] if "session=" in args.session else args.session
                    out["session_restored"] = (new_sid[:8] in pg.url)
                    out["url"] = pg.url
                    # existing conversation keeps its agent; only pick model
                elif args.agent:
                    out["agent_switched_to"] = ap.switch_agent(pg, args.agent)

                if args.model:
                    out["model_select"] = select_model(pg, args.model)

                if not args.prompt:
                    out.update(ok=False, result="NO_PROMPT")
                else:
                    res = send_and_capture(pg, args.prompt, wait_s=args.timeout)
                    out["reply"] = res["reply"]
                    out["elapsed"] = res["elapsed"]
                    out["ok"] = bool(res["reply"])

            ctx.close()
        finally:
            browser.close()

    out["at"] = datetime.now(TZ_CN).isoformat(timespec="seconds")
    out["agent"] = args.agent or "current"
    out["model"] = args.model or "current"
    out["session"] = args.session or "new"
    if args.task == "send":
        out["prompt"] = args.prompt
    path = record(out)
    out["transcript"] = path
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
