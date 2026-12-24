# Agent 执行者与模型 / 会话链接实测（2026-12-24）

测试对象：`https://atomgit.com/dashboard` 的「Agent 对话」面板（headless Chromium + 登录 cookie）。

## 1. 两个执行者可以互相切换

入口：输入框左侧执行者徽标（`@AtomCode`）→ 弹出「选择云端 Agent」。

| 执行者 | 额度显示（测试时） | 备注 |
| --- | --- | --- |
| 华为云码道 CodeArts Agent | 通用模型用量 10M / 60M（17%），有效期至 2026-12-28 | 模型多，含限时体验 |
| AtomCode Agent | 5 小时请求 8 / 300（2%），重置时间 17:05 | 模型少，仅 Qwen/GLM |

切换后聊天头部副标题从「AtomCode Agent · 普通会话」变成「华为云码道 CodeArts Agent · 普通会话」，
模型下拉也从 `Qwen4-35B-A3B` 变成 `DeepSeek-V4.1-Flash-1017`。

弹层顶部写明「**每个对话只能使用一个执行者**」：切换执行者只作用于当前（新）对话，
已开始的对话不能中途换执行者。

## 2. 切到 CodeArts 后可选模型更多

| 执行者 | 可选模型 |
| --- | --- |
| AtomCode Agent | `Qwen4-35B-A3B`、`glm5.3-flash` |
| CodeArts Agent | `DeepSeek-V4.1-Flash-1017`（默认）、`GLM-5.3-Flash`、`GLM-5.3`、`Kimi-K3.1-Pro`、`Kimi-K3` |

CodeArts 侧五个模型在 UI 上都标「【限时体验】」。模型清单接口：
`GET /api/v1/agent-router/atomcode/models/builtin`、`GET /api/v1/agent-router/madao/models/builtin`。

## 3. 浏览器原生能力：如果想让某个会话换个执行者

没有页面入口，但底部输入框旁的执行者徽标可以在**新对话**里先选执行者再开始；
同一个 session_id 再打开时沿用原执行者。要换只能新建对话。

## 4. 会话链接能再次触发对话（关键结论）

- 会话列表：`GET https://copilot-agent.atomgit.com/api/v1/agent-router/session-query/normal?page_num=1&page_size=20`（页面内 fetch，`credentials: include`）。
- 真实会话链接：`https://atomgit.com/dashboard?session=<session_id>`。
- 实测链路：
  1. 新建对话发「探针测试A，只回复：A1」；
  2. 约 10 秒后会话落库，`session-query` 里出现该会话，拿到 `session_id`（例：`7e0fca22-…`）；
  3. 用 `?session=<id>` 打开，历史可还原；
  4. 在同一链接里发「探针测试B，只回复：B1」，4 秒内收到助手回复 `B1` —— **同一对话可用保存的链接再次触发对话**。
- 反面：刚发消息时地址栏里的 `?session=optimistic-<ts>-<hash>` 是乐观 ID，隔一会儿再打开**还原不了历史**，不能当链接用。

## 5. 落地脚本

`agent_probe.py` 把上述动作固化下来：

```bash
export ATOMGIT_COOKIE="…; …"
python agent_probe.py --mode sessions          # 列会话（含 session_id / 执行者）
python agent_probe.py --mode switch --agent codearts   # 切执行者并列出模型
python agent_probe.py --mode models            # 当前执行者的模型清单
python agent_probe.py --mode send --session-id <uuid> --text "继续，只回复：ok"
```

## 6. 注意事项

- `copilot-agent.atomgit.com` 是跨域服务，直接 `requests` 带 cookie 会 401，必须在页面内 fetch 或真实点击；
- 会话落库有延迟（本次约 10 秒），脚本应先轮询 `session-query` 拿 id，再拼链接；
- 测试会话会真实写入账号，脚本默认只在指定 session 上发消息，不碰历史会话。