# 普通终端和其他 Agent

在受信的本地 Linux 账户中，按[共享核心说明](../../docs/shared-core.md)安装一次。推荐 MCP 只开放建场和查询；有终端权限的可信主持可以直接运行以下命令。

```sh
rt() { python3 -IB hosts/generic/entry.py --client local-owner "$@"; }
rt list
printf '%s' '比较可重复使用的两种包装' | rt plan --mode lite
# 或：rt plan --json < 本人核对过的私有输入.json
```

`--client` 必填，格式为 `[a-z][a-z0-9_-]{0,47}`。使用每个调用方自己固定的名称，不把来自消息体的值作为身份。与 [MCP](MCP.md) 使用相同 client 即可在本机取回同一场；这只是命名空间，并非抵御同一系统账户恶意程序的认证。

确认后续步骤见[主持流程](../hermes/README.md#发起等待取回)，替换其中的 `rt` 函数即可；普通 CLI 没有 `--desktop`。未明确批准前不要使用 `start` 或 `resume`。`list`、`show`、`report` 不调用模型。当前协议没有托管远程服务。
