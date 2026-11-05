# Roundtable · 多 AI 圆桌讨论

面向 OpenClaw 的多模型讨论技能，统一提供 **Lite / Plus / Pro** 三种模式，支持 **2–6 个讨论模型、1–5 轮讨论**。默认中文交付。

## 三种模式

| 模式 | 主持方式 | 流程与用途 |
|---|---|---|
| Lite | 固定 Python 脚本 | 独立作答 → 互看匿名参考改稿 → 相互表态，脚本统计共识；适合快速收集多角度意见 |
| Plus | 当前会话模型 | 独立作答 → 匿名互审改稿；主持整理共识和分歧，不另写第四份答案 |
| Pro | 当前会话模型 + 一位裁判 + 终稿复查 | 检索、证据台账、匿名评审与分档；适合需要查证的重要判断 |

多模型一致不等于事实正确。Pro 的材料覆盖和检查也不能替代必要的专业判断。

## 仓库结构

本仓库采用 **OpenClaw 智能体工作区模板** 布局，而不是只有一个可任意移动的 SKILL.md：

```text
AGENTS.md                    # 专用入口及成员边界
settings.json                # 默认模式
lite/settings.json           # Lite 阵容与轮数
plus/settings.json           # Plus 阵容与轮数
pro/team-settings.json       # Pro 阵容、裁判、复查与检索设置
skills/roundtable/
  SKILL.md                   # 技能入口
  INSTALL.md                 # 维护说明
  scripts/                   # 分流、话题设置、测试、发布
  engines/{lite,plus,pro}/    # 三套引擎、流程、模板和测试
```

## 安装与环境

1. 安装并配置 [OpenClaw](https://github.com/openclaw/openclaw)。Python **3.10+**（含 `zoneinfo`）；Python 逻辑使用标准库，不需要额外 pip 依赖。
2. 将仓库克隆到一个**新的专用工作区**：

   ```bash
   git clone https://github.com/WenLiCG/roundtable.git roundtable-workspace
   cd roundtable-workspace
   python3 -I skills/roundtable/scripts/roundtable.py test
   ```

3. 在 OpenClaw 的智能体设置中创建 ID 为 **`roundtable`** 的智能体，工作区指向该目录，并选择一个已配置的主持模型。不要直接用模板覆盖已有工作区的 AGENTS.md 或配置。
4. 将 Lite、Plus、Pro 的设置文件里的模型 ID 改为你的 OpenClaw 实际可调用的模型；Pro 还需配置裁判、复查和检索能力。随附模型名是原始示例，**不是可用性保证**，也没有附带任何 API 密钥、模型额度或第三方账户。
5. 给主持配置流程所需的文件、命令、检索与子任务工具。完整流程见各引擎 `MODE.md` 和 Pro 的 `references/runtime.md`。不同版本的子任务工具接口可能不同，应按当前 OpenClaw 的工具签名调用。
6. 先检查分流，再用一个短问题验证实际模型调用和结果交付：

   ```bash
   python3 -I skills/roundtable/scripts/roundtable.py route \
     --session-key agent:roundtable:main
   python3 -I skills/roundtable/scripts/roundtable.py status
   ```

### Lite 兼容性注意

Lite 使用 Linux 的 `fcntl`，聊天后台运行依赖用户级 systemd 和 OpenClaw CLI；模型调用依赖 `openclaw agent exec`，自动投递依赖部署版本提供相应 Gateway 方法并允许调用。公开版代码保留原实现，不保证所有平台或 OpenClaw 版本都支持这些接口。

可先用前台模式测试（**会产生真实模型调用和相应费用**）：

```bash
python3 -I skills/roundtable/engines/lite/scripts/rtl.py ask "你的问题"
```

后台运行、消息交付和子任务调用必须服从部署环境的工具与权限策略；如果当前策略不允许，不应绕过策略。

## 使用

在专用智能体中直接提问；文字可指定“用 Lite / Plus / Pro 讨论”。没有话题设置时默认 **Plus**。默认三个讨论席、三轮；其余模型、轮数与评审配置见各模式设置文件。

输入框中的模式下拉、增减席位和评审按钮属于另一个 **`roundtable-controls` UI 插件，未包含在本仓库**。不安装该插件也可以使用默认设置及流程支持的文字/命令参数。变更仅影响新场次，已开始的场次使用冻结设置。

## 测试与版本

- 统一技能版本：`1.0.0`。
- 引擎版本：Lite `1.3`、Plus `1.3`、Pro `10.6`。
- 运行所有回归测试：`python3 -I skills/roundtable/scripts/roundtable.py test`。
- 测试覆盖脚本和协议校验；**不代表已经在你的环境中完成真实多模型端到端验收**。
- 维护及本地打包：见 [INSTALL.md](skills/roundtable/INSTALL.md)。本地 `release` 会包含工作区模板文件和设置，不要把个人资料或凭据写进这些文件后公开上传。

## 隐私与安全

仓库不包含原部署的对话、讨论运行记录、附件、凭据、会话选择或本机用户资料。运行数据默认由 `.gitignore` 排除；推送前仍应检查 `git diff --cached`。

成员访问范围由任务协议约定，**不是强制安全沙箱**。建议使用独立工作区，按实际 OpenClaw 版本配置工具权限；讨论结论不构成对外发布、部署、修改项目或付费操作的授权。

## 许可

当前未指定开源许可证。公开可见不代表获得了额外的使用、修改或分发授权；如需采用特定开源许可证，请先由仓库所有者确认。
