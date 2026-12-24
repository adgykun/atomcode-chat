#!/usr/bin/env python3
"""AtomGit Agent 探针：切换执行者、列模型、按会话链接继续对话。

用于验证（2026-12-24 实测）：
    - 一个对话只能用一执行者（AtomCode Agent / 华为云码道 CodeArts Agent），可在新建对话时切换；
    - CodeArts 侧可选模型更多（DeepSeek / GLM / Kimi），AtomCode 侧只有 Qwen4-35B-A3B、glm5.3-flash；
    - 会话落库后 `https://atomgit.com/dashboard?session=<uuid>` 能还原历史并继续发消息；
      未落库的 `optimistic-…` 链接不可复用。

用法：
    export ATOMGIT_COOKIE="…; …"     # 必需
    python agent_probe.py --mode sessions
    python agent_probe.py --mode switch --agent codearts
    python agent_probe.py --mode models
    python agent_probe.py --mode send --session-id <uuid> --text "继续，只回复：ok"

说明：全部走真实浏览器（headless），不调用私有接口签名；会话列表用页面内 fetch，
因为 copilot-agent 是跨域服务，直接 requests 带 cookie 会 401。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

DASHBOARD = "https://atomgit.com/dashboard"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SESSION_API = ("https://copilot-agent.atomgit.com/api/v1/agent-router/"
               "session-query/normal?page_num=1&page_size=20")
AGENT_LABEL = {"atomcode": "AtomCode Agent", "codearts": "华为云码道"}


def cookies_from_env() -> list[dict]:
    raw = (os.environ.get("ATOMGIT_COOKIE") or "").strip()
    if not raw:
        raise SystemExit("ATOMGIT_COOKIE 未设置")
    out = []
    for chunk in raw.split(";"):
        chunk = chunk.strip()
        if chunk and "=" in chunk:
            name, value = chunk.split("=", 1)
            out.append({"name": name, "value": value, "domain": ".atomgit.com", "path": "/"})
    return out


def body_text(pg) -> str:
    return pg.evaluate("() => document.body.innerText")


def list_sessions(pg) -> list[dict]:
    return pg.evaluate(
        """async (url) => {
            const r = await fetch(url, {credentials: 'include'});
            return await r.json();
        }""",
        SESSION_API,
    )


def open_dashboard(browser):
    ctx = browser.new_context(user_agent=USER_AGENT, locale="zh-CN",
                              viewport={"width": 1500, "height": 1000})
    ctx.add_cookies(cookies_from_env())
    pg = ctx.new_page()
    pg.goto(DASHBOARD, wait_until="domcontentloaded", timeout=60000)
    pg.wait_for_timeout(6000)
    return ctx, pg


def current_agent(pg) -> str:
    try:
        return pg.locator(".ac-chat-subtitle-text").first.inner_text().strip()
    except Exception:  # noqa: BLE001
        return "?"


def switch_agent(pg, agent: str) -> str:
    """点输入框左侧的执行者徽标（@AtomCode / @CodeArts），在弹层里换执行者。"""
    target = AGENT_LABEL[agent]
    chip = pg.locator("text=@Atom").first
    chip.click(timeout=6000)
    pg.wait_for_timeout(2000)
    if "选择云端" not in body_text(pg):
        return "dialog not opened"
    pg.locator(f"text={target}").first.click(timeout=6000)
    pg.wait_for_timeout(3500)
    return current_agent(pg)


def list_models(pg) -> list[str]:
    trigger = pg.locator(".ac-composer-select-trigger").first
    if not trigger.count():
        return []
    before = body_text(pg)
    trigger.click(timeout=6000)
    pg.wait_for_timeout(2000)
    after = body_text(pg)
    added = [ln.strip() for ln in after.split("\n")
             if ln.strip() and ln.strip() not in before and re.search(r"[A-Za-z]", ln)]
    # 只留像模型名的行（DeepSeek-V4.1-Flash-1017 / GLM-5.3 / Kimi-K3 …）
    models = [ln for ln in added if re.match(r"^[A-Za-z][A-Za-z0-9._-]{2,40}$", ln)]
    pg.keyboard.press("Escape")
    return models


def send_message(pg, text: str, *, wait_s: int = 90) -> bool:
    box = pg.locator("textarea, [contenteditable='true']").first
    box.click()
    box.type(text)
    pg.keyboard.press("Enter")
    # 助手回复出现「只回复」的目标词：用最近气泡里新出现的短行判断
    marker = re.sub(r".*[：:]\s*", "", text).strip()
    for _ in range(max(3, wait_s // 3)):
        pg.wait_for_timeout(3000)
        lines = [ln.strip() for ln in body_text(pg).split("\n")]
        if marker and marker in lines:
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["sessions", "switch", "models", "send"], required=True)
    ap.add_argument("--agent", choices=["atomcode", "codearts"], default="codearts")
    ap.add_argument("--session-id", default="")
    ap.add_argument("--text", default="继续，只回复：ok")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx, pg = open_dashboard(browser)
        out = {"mode": args.mode, "ok": True}

        if args.mode == "sessions":
            data = list_sessions(pg)
            out["total"] = data.get("total")
            out["sessions"] = [
                {"session_id": s["session_id"], "agent": s["agent_source"],
                 "title": (s.get("title") or "")[:40], "last_active": s["last_active_time"]}
                for s in data.get("sessions", [])
            ]

        elif args.mode == "switch":
            out["before"] = current_agent(pg)
            out["after"] = switch_agent(pg, args.agent)
            out["models"] = list_models(pg)

        elif args.mode == "models":
            out["agent"] = current_agent(pg)
            out["models"] = list_models(pg)

        elif args.mode == "send":
            if not args.session_id:
                out.update(ok=False, error="--session-id 必填（先把会话落库再取 id）")
            else:
                pg.goto(f"{DASHBOARD}?session={args.session_id}",
                        wait_until="domcontentloaded", timeout=60000)
                pg.wait_for_timeout(7000)
                out["url"] = pg.url
                out["history_restored"] = args.session_id[:8] in pg.url
                out["replied"] = send_message(pg, args.text)

        print(json.dumps(out, ensure_ascii=False, indent=1))
        ctx.close()
        browser.close()
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())