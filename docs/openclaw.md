# 在 OpenClaw 里安装和更新

> **1.1.0 到 1.2.1 的改动没有在 OpenClaw 真机上测试过。** 开发机上没有 OpenClaw，下面标“离线测过”的，是用替身和临时工作区跑的自动测试。正式使用前，请先按[验收清单](#验收清单)跑一遍。

1.2.1 共用引擎修正了 Lite 的正文提取和 Pro 的改稿、取证及裁决判断，减少了 Lite、Plus 的重复读写。OpenClaw 的派发方式和 Plus 的显式限字命令没有变化。

## 1.2.0 对 OpenClaw 改了什么

这一版主要是让 Hermes 也能用 Pro，并把代码精简了一遍。OpenClaw 的派发方式、设置和 `MODE.md` 里的命令都没有变。

去掉的内容：没有 `run.json` 的旧场次、写成 Markdown 的旧证据表；Plus 验收后再核对一遍文件有没有被改过；`debate.py` 的 `release` 和 `verify-release`（用 `roundtable.py` 的同名命令）；`MODE.md` 没提到的几个选项。

Lite 有三处不同：停止时后台进程立即退出，之后可以用 `rtl.py run` 接着跑；讨论在不在跑、该停哪个进程，改看场次目录里的 `runner.lock`，不再看 systemd 单元名和 `pid` 文件；调用失败的重试改由和其他宿主共用的席位代码完成。Pro 引擎有这些改动，除判定表的措辞外都离线测过：

| 改动 | 影响 |
|---|---|
| 引文里带反引号、加粗或表格竖线时，也能在原文里定位 | 以前会因此判成“找不到”或“缺材料”，结论的可信程度可能被误降 |
| 要成品时，草稿超字数、格式不对写进“必须修正”，不再算硬约束不满足 | 以前合并时已经改好了，档位仍会被封在“无法形成可靠结论” |
| 问题包“参考资料”里列出的本机文件，不再报成“内部路径” | 少一条误报 |
| 裁判材料预检也认得 Gemini 和 Grok 的自报身份；Grok 算作单独的厂商 | 匿名检查更严 |
| 网页里有回车符时，缓存也能用了 | 以前每次都要重新抓，网站临时出错就会让 `judge-input` 失败 |
| 判定表写明：用户给的材料讲用户自己的情况，算“直接一手” | 以前没写，这类事实可能只判到“有条件” |
| 判定表统一：只在一部分范围内适用的证据，算支持度时降一级 | 以前三处说法不同，同一条证据可能被降两次 |
| 复查任务会列出 `deliverable/` 子目录里的文件，自检也认；点开头的文件和 `node_modules`、`venv`、`__pycache__` 不列 | 以前只看最上面一层，成品是代码时，复查者看不到 `src/` 里的内容 |
| 裁决没完成时改了材料，用 `task JUDGE --retry` 就会从头裁决 | 以前要另加 `--set NEW_MATERIALS=1` |
| 同一场的命令排队执行，不再给 `run.json` 记版本号 | 以前几条命令同时运行时，后写的会报“场次已变化”，要重来 |
| 换过裁判时，审计附录写实际裁决的型号 | 以前写的是开场时的裁判 |
| 重新裁决后，“必须修正”的内容变了就要重新处理 | 以前只看编号：新的 M1 会沿用旧 M1 的“已落实”或“不采纳”，漏掉也不提示 |
| 实际型号写成“未报告”时，按请求的型号判断裁判是不是同厂商 | 以前会漏掉“裁判与被选方案同厂商”的封顶 |

`debate.py init` 多了 `--helper`、`--native`、`--host` 三个可选参数，不写就和以前一样。

## 1.1.0 对 OpenClaw 改了什么

`provider/model` 形式的型号，派发方式没有变；投递消息和话题设置也没有变。唯一新增的派发方式在 Lite：型号写成 `codex/…`、`claude/…`、`agy/…`、`hermes/…` 时，直接调用本机对应的命令行，不经过 OpenClaw。

其余改动是修正讨论规则里的错误：

| 模式 | 改动 | 验证 |
|---|---|---|
| 三种 | 答案的代码块里有 `## 标题` 时，正文不再被截断 | 离线测过 |
| 三种 | 可以把本机设置写进 `*.local.json`，更新时不冲突 | 离线测过 |
| Plus | 新增 `rt.py cancel`，放弃的场次不再一直显示“未完成” | 离线测过 |
| Plus | “Scopus”这类词不再被误认成模型名 | 离线测过 |
| Lite | 停止后不会再被改写成“失败”，也不会误报“各方都完成” | 离线测过 |
| Lite | 表态外面多套一层代码块时也能识别 | 离线测过 |
| Lite | 表态理由逐条列出，写明是谁对谁的看法 | 离线测过 |
| Lite | 每次调用用单独的工作目录 | 离线测过 |
| Pro | 已被有效反证推翻的主张，不再改成“未核验” | 离线测过 |
| Pro | D–F 席不再收到错误的职责；固定轮数没跑满时必须说明 | 离线测过 |
| Pro | 新增 `debate.py cancel` | 离线测过 |
| 入口 | 会话键先校验再拼进命令，不能夹带其他命令 | 离线测过 |

审查清单逐条的处理结果见 [review-1.0.0.md](review-1.0.0.md)。

## 首次安装

1. 安装并配置 [OpenClaw](https://github.com/openclaw/openclaw)，准备 Python 3.10 以上。
2. 把仓库克隆到一个新的专用工作区，跑一遍测试：

   ```bash
   git clone https://github.com/WenLiCG/roundtable.git roundtable-workspace
   cd roundtable-workspace
   python3 -I skills/roundtable/scripts/roundtable.py test
   ```

3. 在 OpenClaw 里新建 ID 为 `roundtable` 的智能体，工作区指向这个目录，并选一个主持模型。不要用模板覆盖已有工作区的 `AGENTS.md`。
4. 在 `lite/settings.local.json`、`plus/settings.local.json`、`pro/team-settings.local.json` 里写上你能调用的模型。仓库里的模型名只是示例。
5. 给主持开放流程需要的文件、命令、检索和子任务工具，见各引擎的 `MODE.md` 和 Pro 的 `references/runtime.md`。

Lite 只支持 Linux，后台运行依赖用户级 systemd。输入框上方的模式下拉和席位按钮来自另一个插件 `roundtable-controls`，不在本仓库；没有它也能用默认设置和文字指定。

## 从 1.0.0 更新

先确认没有正在进行的讨论：`python3 -I skills/roundtable/scripts/roundtable.py status`。

**工作区本来就是 `git clone` 的：**

1. 备份整个工作区。
2. 用 `git diff` 看改过哪些设置，把改动抄到对应的 `*.local.json`，再用 `git checkout -- <文件>` 还原。
3. 运行 `git pull`，然后跑测试。以后更新只需要运行 `roundtable.py update`。

**工作区是复制或解压来的：**

1. 把新版本克隆到另一个目录，不要覆盖旧目录。
2. 复制这些记录：`.roundtable/`、`lite/runs/`、`plus/runs/`、`pro/debates/`、`pro/.host/`。
3. 把旧设置里改过的项写进新目录的 `*.local.json`。
4. 在 OpenClaw 里把智能体 `roundtable` 的工作区改成新目录。

**要退回：** 克隆的工作区运行 `git reset --keep <更新前的版本号>`，`update` 完成时会打印这个版本号；复制来的把工作区改回旧目录。

## 验收清单

有条件时按顺序做，前两项不调用模型：

- [ ] `roundtable.py test` 全部通过。
- [ ] `roundtable.py route --session-key agent:roundtable:main` 输出的阵容，和 `*.local.json` 里写的一致。
- [ ] Lite：2 席 1 轮，进度和结果能自动发到对话里。
- [ ] Lite：讨论中途停止，几秒后状态仍是 `cancelled`，对话里没有收到失败提示。
- [ ] Plus：3 席 2 轮，成员能写文件，主持能被唤醒，最后收到摘要和 `final.md`。
- [ ] Plus：说“不要了”，主持运行 `rt.py cancel`，之后这一场不再出现在未完成列表里。
- [ ] Pro：选一个小问题跑完整流程，最后的 `check` 通过。
- [ ] `roundtable.py update` 能更新，并且本机设置还在。

出问题时，记下 OpenClaw 版本、场次目录里的 `run.json` 和报错原文。

## 以后要不要改用 discuss.py

`discuss.py` 能让 OpenClaw 和 Hermes 用同一套派发、重试和续跑，三种模式都支持。`seats/openclaw.py` 已经写好，但只用替身测过。改用之前，先在真机上确认这条命令能返回正文和型号（它和 `seats/openclaw.py` 用的参数相同）：

```bash
mkdir -p /tmp/rt-probe && echo "只回答：你好" > /tmp/rt-probe/task.md
openclaw agent exec --model <provider/model> --json --timeout 600 --cwd /tmp/rt-probe --message-file /tmp/rt-probe/task.md
```

可用的话，再让 Plus 改用 `discuss.py`。在那之前，OpenClaw 继续用现在的派发方式。
