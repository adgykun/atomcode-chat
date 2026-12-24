# atomcode-chat

用 GitHub Actions 操控 **AtomCode 模型对话**：CLI 登录授权 → 发一条提问 → 把回答存进仓库。

> **当前阶段：测试用，只手动触发**（cron 已移除）。没有固定任务，验证无误再决定要不要恢复定时。

| 项 | 说明 |
| --- | --- |
| 触发 | 仅 `workflow_dispatch`，可选 prompt 与 model |
| 对话 | `atomcode -p "<prompt>" --output-format text`（可加 `--model`），提示词可按 `prompts.txt` 轮换 |
| 记录 | `runs/YYYY-MM.jsonl`，每行一条：时间、提示词、模型、回答、退出码、耗时 |
| 告警 | 失败推飞书，同一异常 8 小时内只推一次 |

## 凭据

| Secret | 必填 | 说明 |
| --- | --- | --- |
| `ATOMGIT_COOKIE` | 是 | atomgit.com 的完整 cookie。**由 `atomgit-grow` 仓库每轮自动同步过来**，不用手动维护 |
| `FEISHU_WEBHOOK` | 可选 | 飞书群机器人 webhook，配了才推异常 |

## 手动跑一次

Actions 页 → `atomcode-chat` → Run workflow：

- `prompt`：留空用 `prompts.txt` 的轮换提示词，填了就用这句；
- `model`：留空用默认 `AtomGit-Qwen4-35B-A3B`；可填 `AtomGit-glm5.3-flash` 试试切换。

脚本侧对应环境变量：`ATOMCODE_PROMPT`、`ATOMCODE_MODEL`。

## 模型切换（实测）

配置文件 `~/.atomcode/config.toml` 里有两个模型：

| 配置名 | 实际模型 | 上下文 | 当前套餐能否用 |
| --- | --- | --- | --- |
| `AtomGit-Qwen4-35B-A3B`（默认） | `Qwen4-35B-A3B` | 1,000,000 | ✅ 可用 |
| `AtomGit-glm5.3-flash` | `glm5.3-flash` | 512,000 | ❌ 403，`model is not enabled for codingplan 'Lite-beta'` |

切换方式就是 CLI 的 `--model`（或 `--provider`）参数，底层等价于改请求体里的 `model` 字段：

```bash
atomcode -p "reply with exactly: ok" --model AtomGit-glm5.3-flash
```

调用不存在的模型名（如 `no-such-model`）返回的是同一句 403 文案，说明校验在服务端、按套餐白名单放行。

## 接口（抓包结果）

对话走 OpenAI 兼容接口：

```
POST https://llm-api.atomgit.com/v1/chat/completions
content-type: application/json
authorization: Bearer <AtomCode 登录后的 OAuth token>   # 来自 ~/.atomcode/auth.toml，不是 atomgit cookie
user-agent: atomcode/5.3.0

{"model":"Qwen4-35B-A3B","messages":[{"role":"system",...},{"role":"user",...}]}
```

- 一次对话会发两个请求：主对话 + 一个「给会话起标题」的小请求，都是同一个 endpoint；
- `model` 字段就是切换模型的开关：默认传 `Qwen4-35B-A3B`，用 `--model AtomGit-glm5.3-flash` 时传的是配置名 `AtomGit-glm5.3-flash`；
- 403 响应形如 `{"error":{"message":"model is not enabled for codingplan 'Lite-beta'","type":"auth_error","code":"403"}}`；
- 令牌是 OAuth access token，不是 cookie；cookie 只在 `atomcode login` 授权那一步用得到。

## 登录是怎么过的

`atomcode login` 是 OAuth 设备流：CLI 打印 `https://acs.atomgit.com/s/<id>`，
脚本用 Playwright 注入 cookie 打开该页并点击 **Authorize**，CLI 随即 `Logged in as <user>`。
每次 Actions 都是干净环境，所以每轮都要重新登录一次（约 30 秒）。

## 本地运行

```bash
pip install -r requirements.txt
python -m playwright install chromium
export ATOMGIT_COOKIE="…; …"
export ATOMCODE_PROMPT="用一句话介绍你自己"      # 可选
export ATOMCODE_MODEL="AtomGit-glm5.3-flash"    # 可选，默认 Qwen
python atomcode_chat.py
```

退出码：`0` 正常 · `1` 对话失败/超时 · `2` 配置或登录失败。

## 注意

- 每次对话都消耗 CodingPlan 额度（5 小时窗口），频率别调得太密；
- 仓库是 public，Actions 分钟不计入额度；cookie 只放 secret，不要写进代码或历史提交。

## Agent 执行者与模型 / 会话链接（探针）

- `agent_probe.py`：列会话（含 `session_id`）、切换执行者（AtomCode / 华为云码道 CodeArts）、列模型、按会话链接继续发消息。
- 结论详见 [docs/agent-test-report.md](docs/agent-test-report.md)：两执行者可互切（一对话只用一执行者）；CodeArts 侧 5 个模型（DeepSeek/GLM/Kimi），AtomCode 侧 2 个；会话落库后 `dashboard?session=<uuid>` 可还原历史并继续对话，`optimistic-…` 链接不可复用。

```bash
export ATOMGIT_COOKIE="…; …"
python agent_probe.py --mode sessions
python agent_probe.py --mode switch --agent codearts
python agent_probe.py --mode send --session-id <uuid> --text "继续，只回复：ok"
```

## Web 可配置入口（atomcode-web）

在 **Actions → atomcode-web → Run workflow** 里直接下拉选择，就能"选执行者 / 选模型 / 选要续的对话 / 填提示词"。

> 机制：拿 `ATOMGIT_COOKIE` 去打开 `https://atomgit.com/dashboard?session=<id>`（固定会话链接），历史由服务端还原后直接续发——**不需要本地会话持久化**。列会话/模型、发送与抓回复均由 `atomcode_web.py` 通过无头浏览器完成，结果写入 `runs/YYYY-MM.jsonl` 并提交回仓库。

### 输入项

| 输入 | 说明 |
| --- | --- |
| `task` | `send`=发/续对话；`sessions`=列出云端会话（拿 session_id）；`models`=列出当前执行者可用模型 |
| `agent` | `keep`/`atomcode`(AtomCode)/`codearts`(华为云码道)；**已指定 session 续聊时忽略**（沿用该会话原执行者） |
| `model` | 下拉选模型，`keep`=保持当前；可用：`Qwen4-35B-A3B`、`glm5.3-flash`（AtomCode），`DeepSeek-V4.1-Flash-1017`、`GLM-5.3-Flash`、`GLM-5.3`、`Kimi-K3.1-Pro`、`Kimi-K3`（CodeArts） |
| `model_custom` | 自定义模型名，非空则覆盖 `model` 下拉 |
| `session` | 要续的对话 `session_id` 或完整 dashboard 链接；**留空=新建对话** |
| `prompt` | 提示词，留空则按 `prompts.txt` 当天轮换 |
| `timeout` | 等待回复超时秒数，默认 180 |

### 怎么拿到"要续的哪个对话"

1. 先跑一次 `task=sessions`，输出里每条会话都有 `session_id`（如 `7e0fca22-…`）；
2. 或直接从浏览器地址栏 `https://atomgit.com/dashboard?session=<uuid>` 里复制 `uuid`；
3. 把该 id 填到下一次 `task=send` 的 `session` 输入里即可续上。

### 本地等价命令

```bash
export ATOMGIT_COOKIE="…; …"        # 或 --cookie-file .atomgit-cookie（Netscape 导出）
python atomcode_web.py --task sessions
python atomcode_web.py --task send --session 7e0fca22-... --model Qwen4-35B-A3B --prompt "继续，只回复：ok"
python atomcode_web.py --task send --prompt "只回复：ok"            # 新建对话
```

### 注意

- 同一会话同时只能有一个对话操作，若上次被中途打断，可能出现 `session_busy`，稍等或换会话即可；
- `model`/`agent` 需与服务端套餐白名单匹配，未开通的模型会返回 403（`model is not enabled for codingplan ...`）；
- `runs/` 会提交回仓库，公开仓库注意内容留痕。
