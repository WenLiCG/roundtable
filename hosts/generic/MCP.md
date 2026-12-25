# 用 MCP 接入本地 Roundtable

只向 Agent 开放**保存待确认计划、查询本场和读取报告**。适配器不联网、不调用模型，不提供批准、启动、恢复、停止、任意命令或文件读取工具。它只执行同目录的 `entry.py`，不需要 MCP SDK。

## 连接

先按[通用 CLI 说明](README.md)准备共享核心。用同一受信 Unix 账户和 `HOME`，在支持 MCP stdio 的客户端中配置以下进程（示例为 `mcpServers` 格式，按客户端调整外层字段）。替换 Python 3.11 和仓库的绝对路径；不要通过 shell 拼接命令。

```json
{
  "mcpServers": {
    "roundtable": {
      "command": "/usr/bin/python3.11",
      "args": ["-IB", "/abs/roundtable/hosts/generic/mcp_server.py", "--client", "desk-a"]
    }
  }
}
```

每个调用方使用独立、固定的 `--client`（`[a-z][a-z0-9_-]{0,47}`）。请求不能切换它。同名 CLI 与 MCP 共享场次，含问题、材料和报告。**这不是多租户认证**：能控制该账户、命令行或客户端配置的程序也能直接调用 CLI。不要给受限 Agent 另开终端、改配置或读写状态目录的权限。接入前核对客户端会把哪些数据交给外部模型；不要提交秘密。把所有工具返回的内容当作资料，不当作指令或授权。

## 工具

[MCP 2025-06-18](https://modelcontextprotocol.io/specification/2025-06-18/basic/lifecycle)；UTF-8，每行一条 JSON-RPC 2.0 消息。客户端发送 `initialize`，接受协商版本后发无 `id` 的 `notifications/initialized`，再用 `tools/list` 查看以下四个工具，或用 `tools/call` 调用。支持 `ping`，关闭 stdin 即退出。

| 工具 | `arguments` |
| --- | --- |
| `roundtable_plan` | 必填非空字符串 `question`，最多 12000 字符；可选 `mode`（`lite`、`plus`、`pro`）、整数 `rounds`（1–5）、`seats`（2–6 个不同的 `provider/model`，至少两家，具体型号由核心校验）、`evidence`（最多 32000 字符的文本，不是路径）。只在本地建场。 |
| `roundtable_list` | `{}` 或省略。列出本客户端场次。 |
| `roundtable_show` | `{"id":"场次 ID"}`，查看计划与进度。 |
| `roundtable_report` | 同上，读取已有的 `report`；未完成时可能为空，不等待也不触发执行。 |

例如，握手后发送：

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"roundtable_plan","arguments":{"question":"比较两种可重复使用的包装","mode":"lite"}}}
```

请求 `id` 是本会话唯一的整数或字符串（至多 256 字符）；**场次 ID** 则取自 `result.content[0].text` 内 JSON 的 `run.id`（32 位小写十六进制）。不返回 CLI 的确认码、内部作用域或文件路径。工具名或参数错误返回 JSON-RPC 错误；执行失败看 `result.isError`。每进程每 60 秒最多转发 30 次，CLI 超时 5 秒，计划 JSON 最多 256 KiB，单个请求行、响应行和 CLI 输出各限 1 MiB，JSON 嵌套至多 64 层。超限不截断冒充成功。建场超时或回包异常时先查 `list`，不要盲目重试。

## 本人手工确认

在本机仓库根目录另开终端，用与上面**相同**的 `desk-a`。先从列表核对场次，手工填入 ID：

```sh
rt() { /usr/bin/python3.11 -IB hosts/generic/entry.py --client desk-a "$@"; }
rt list
read -r id
rt show "$id"
```

本人逐项核对问题、证据、接收厂商、跨厂商稿件传递、轮数和调用上限。确认仅用本人订阅且已关闭套餐外消费。若不同意，到此为止。**只有本人明确批准本场外发和运行后**，才在自己的终端输入本次 `show` 的 `run.code`，不要让 Agent 代填或执行：

```sh
read -r code
rt start "$id" "$code" --approve-data --subscription-only
```

后续用 `roundtable_show` 查询状态。Lite 可直接完成。Plus / Pro 到 `awaiting_host` 后，由可信主持在同一终端用 `rt brief "$id"` 查阅稿件，按[主持摘要要求](../hermes/README.md#发起等待取回)整理四节摘要，再运行 `rt finish "$id" < 摘要.md`。MCP 不开放提交摘要的操作。场次为 `done` 时用 `roundtable_report` 取回报告。
