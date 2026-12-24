# atomcode-chat

用 GitHub Actions 定时操控 **AtomCode 模型对话**：每 2 小时一档，自动完成 CLI 登录授权 → 发一条提问 → 把回答存进仓库。

| 项 | 说明 |
| --- | --- |
| 触发 | `cron: '0 */2 * * *'`（12 档/天）+ 手动 `workflow_dispatch`（可带自定义提示词） |
| 对话 | `atomcode -p "<prompt>" --output-format text`，提示词按 `prompts.txt` 每天轮换 |
| 记录 | `runs/YYYY-MM.jsonl`，每行一条：时间、提示词、回答、退出码、耗时 |
| 告警 | 失败推飞书，同一异常 8 小时内只推一次 |

## 凭据

| Secret | 必填 | 说明 |
| --- | --- | --- |
| `ATOMGIT_COOKIE` | 是 | atomgit.com 的完整 cookie。**由 `atomgit-grow` 仓库每轮自动同步过来**，不用手动维护 |
| `FEISHU_WEBHOOK` | 可选 | 飞书群机器人 webhook，配了才推异常 |

`ATOMGIT_COOKIE` 的同步链路：`atomgit-grow` 每轮续期 cookie 后，用 `GH_PAT_WRITE` 把最新值写进本仓库 secret，
所以只要那边在跑，这里的登录态就一直新鲜。首次使用可手动跑一次 `atomgit-grow` 触发同步。

## 手动跑一次

Actions 页 → `atomcode-chat` → Run workflow：

- 留空 prompt：用 `prompts.txt` 里当天的轮换提示词；
- 填 prompt：本次就用这句，不影响轮换。

## 登录是怎么过的

`atomcode login` 是 OAuth 设备流：CLI 打印 `https://acs.atomgit.com/s/<id>`，
脚本用 Playwright 注入 cookie 打开该页并点击 **Authorize**，CLI 随即 `Logged in as <user>`。
每次 Actions 都是干净环境，所以每轮都要重新登录一次（约 30 秒）。

## 本地运行

```bash
pip install -r requirements.txt
python -m playwright install chromium
export ATOMGIT_COOKIE="…; …"
export ATOMCODE_PROMPT="用一句话介绍你自己"   # 可选
python atomcode_chat.py
```

退出码：`0` 正常 · `1` 对话失败/超时 · `2` 配置或登录失败。

## 注意

- 每次对话都消耗 CodingPlan 额度（5 小时窗口），频率别调得太密；
- 仓库是 public，Actions 分钟不计入额度；cookie 只放 secret，不要写进代码或历史提交。