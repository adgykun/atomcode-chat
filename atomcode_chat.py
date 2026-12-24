#!/usr/bin/env python3
"""定时操控 AtomCode 模型对话（GitHub Actions cron 用）。

流程：装 CLI（如缺） → 用 cookie 完成 `atomcode login` 的 OAuth 授权 → `atomcode -p <prompt>` 跑一次对话
→ 把提问与回答追加到 runs/YYYY-MM.jsonl，由 workflow 提交回仓库。

环境变量：
    ATOMGIT_COOKIE   必需，atomgit.com 的完整 cookie 串（由 atomgit-grow 仓库自动同步）
    ATOMCODE_PROMPT  可选，覆盖默认提示词（不填则按 prompts.txt 每天轮换）
    ATOMCODE_MODEL   可选，指定模型（如 AtomGit-glm5.3-flash；默认用配置里的 AtomGit-Qwen4-35B-A3B）
    ATOMCODE_BIN     可选，指定已安装的 atomcode 可执行文件
    ATOMCODE_TIMEOUT 可选，对话超时秒数，默认 240

退出码：0 正常 · 1 对话失败 · 2 配置/登录失败
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

LOGIN_URL_RE = re.compile(r"https://acs\.atomgit\.com/s/[A-Za-z0-9]+")
INSTALL_URL = "https://raw.atomgit.com/atomgit_atomcode/atomcode/raw/main/scripts/install.sh"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
OUT_DIR = "runs"
PROMPT_FILE = "prompts.txt"
TZ_CN = timezone(timedelta(hours=8))


def log(msg: str) -> None:
    print("[atomcode-chat] " + msg, file=sys.stderr, flush=True)


def now_cn() -> datetime:
    return datetime.now(TZ_CN)


def find_binary() -> str | None:
    explicit = (os.environ.get("ATOMCODE_BIN") or "").strip()
    if explicit and os.path.isfile(explicit):
        return explicit
    found = shutil.which("atomcode")
    if found:
        return found
    local = os.path.join(os.path.expanduser("~"), ".local", "bin", "atomcode")
    return local if os.path.isfile(local) else None


def install_binary() -> str:
    prefix = os.path.join(os.path.expanduser("~"), ".local", "bin")
    os.makedirs(prefix, exist_ok=True)
    env = dict(os.environ, ATOMCODE_PREFIX=prefix)
    log("installing CLI into %s" % prefix)
    subprocess.run(["sh", "-c", "curl -fsSL %s | sh" % INSTALL_URL],
                   check=True, env=env, timeout=300,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    binary = os.path.join(prefix, "atomcode")
    if not os.path.isfile(binary):
        raise RuntimeError("install finished but binary missing")
    return binary


def is_logged_in(binary: str) -> bool:
    try:
        out = subprocess.run([binary, "status"], capture_output=True, text=True, timeout=40).stdout
    except Exception:  # noqa: BLE001
        return False
    return "Logged in as" in (out or "")


def login(binary: str, cookie: str, *, timeout_s: int = 180) -> dict:
    from playwright.sync_api import sync_playwright

    proc = subprocess.Popen([binary, "login", "--no-telemetry"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    url = None
    deadline = time.time() + 60
    while time.time() < deadline:
        line = proc.stdout.readline() if proc.stdout else ""
        if not line:
            time.sleep(0.5)
            continue
        m = LOGIN_URL_RE.search(line)
        if m:
            url = m.group(0)
            break
    if not url:
        proc.kill()
        raise RuntimeError("login URL not printed")

    cookies = []
    for chunk in cookie.split(";"):
        chunk = chunk.strip()
        if chunk and "=" in chunk:
            name, value = chunk.split("=", 1)
            cookies.append({"name": name, "value": value, "domain": ".atomgit.com", "path": "/"})

    clicked = "no-button"
    authorized = False
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        context = browser.new_context(user_agent=USER_AGENT, locale="zh-CN")
        context.add_cookies(cookies)
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        clicked = page.evaluate(
            """() => {
                const btn = [...document.querySelectorAll('button,a')]
                    .find(el => /^(Authorize|授权|同意授权)$/.test((el.innerText || '').trim()));
                if (!btn) return 'no-button';
                btn.click();
                return 'clicked';
            }"""
        )
        page.wait_for_timeout(4000)
        authorized = "success" in page.url or "Successful" in (page.content() or "")
        context.close()
        browser.close()

    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if is_logged_in(binary):
            break
        time.sleep(5)
    logged = is_logged_in(binary)
    try:
        proc.kill()
    except Exception:  # noqa: BLE001
        pass
    return {"url": url, "button": clicked, "authorized": authorized, "logged_in": logged}


def chat(binary: str, prompt: str, *, timeout_s: int, model: str = "") -> dict:
    started = time.time()
    cmd = [binary, "-p", prompt, "--no-telemetry", "--output-format", "text"]
    if model:
        cmd += ["--model", model]
    proc = subprocess.run(cmd,
                          capture_output=True, text=True, timeout=timeout_s)
    reply = (proc.stdout or "").strip()
    return {"rc": proc.returncode, "reply": reply[:2000], "elapsed": int(time.time() - started),
            "stderr": (proc.stderr or "").strip()[-400:]}


def pick_prompt() -> tuple[str, str]:
    override = (os.environ.get("ATOMCODE_PROMPT") or "").strip()
    if override:
        return override, "env"
    try:
        with open(PROMPT_FILE, "r", encoding="utf-8") as fh:
            prompts = [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    except OSError:
        prompts = []
    if not prompts:
        prompts = ["用一句话说明你现在使用的模型，以及今天能做的一件小事。"]
    idx = now_cn().timetuple().tm_yday % len(prompts)
    return prompts[idx], "rotating"


def append_record(record: dict) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, now_cn().strftime("%Y-%m") + ".jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return path


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def main() -> int:
    cookie = (os.environ.get("ATOMGIT_COOKIE") or "").strip()
    if not cookie:
        emit({"provider": "atomcode", "task": "chat", "ok": False,
              "result": "CONFIG_ERROR", "message": "ATOMGIT_COOKIE missing"})
        return 2

    prompt, source = pick_prompt()
    timeout_s = int(os.environ.get("ATOMCODE_TIMEOUT") or 240)

    try:
        binary = find_binary() or install_binary()
        login_info = None
        if not is_logged_in(binary):
            login_info = login(binary, cookie)
            if not login_info.get("logged_in"):
                emit({"provider": "atomcode", "task": "chat", "ok": False, "result": "LOGIN_FAILED",
                      "login": login_info, "message": "atomcode login not completed"})
                return 2
        result = chat(binary, prompt, timeout_s=timeout_s, model=(os.environ.get("ATOMCODE_MODEL") or "").strip())
    except subprocess.TimeoutExpired:
        emit({"provider": "atomcode", "task": "chat", "ok": False, "result": "TIMEOUT"})
        return 1
    except Exception as exc:  # noqa: BLE001
        emit({"provider": "atomcode", "task": "chat", "ok": False, "result": "ERROR",
              "message": str(exc)})
        return 1

    record = {
        "at": now_cn().isoformat(timespec="seconds"),
        "prompt": prompt,
        "prompt_source": source,
        "model": (os.environ.get("ATOMCODE_MODEL") or "").strip() or "default",
        "binary": binary,
        "login": login_info,
        "chat": result,
    }
    path = append_record(record)

    ok = result["rc"] == 0 and bool(result["reply"])
    emit({"provider": "atomcode", "task": "chat", "ok": ok,
          "result": "OK" if ok else "CHAT_FAILED",
          "transcript": path, "rc": result["rc"],
          "elapsed": result["elapsed"], "reply_preview": result["reply"][:200]})
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())