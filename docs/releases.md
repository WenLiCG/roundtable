# 共享核心的离线发布

只在已核对、更新期间无人改动的本地 checkout 中运行 `update`。管理器只用 Python 3 标准库，要求本地文件系统支持 POSIX 符号链接、原子重命名及目录 `flock`（Linux）。不下载代码，不安装宿主适配器，不改 profile。自检会执行核心代码；SHA-256 用来识别内容，不能代替来源认证。检出、管理器和安装目录须由本人控制，不能与不受信用户共享写权限。

```sh
python3 -IB manage.py update
python3 -IB manage.py status
# 确认需要切回上一版时：
python3 -IB manage.py rollback
```

默认根目录是 `~/.local/share/roundtable`。仅管理或隔离 staging 时可在任一子命令前后加一次 `--root PATH`，例如 `python3 -IB manage.py status --root "$STAGE"`。它不改变宿主运行时使用的路径。不要传空路径、根目录、含 `..` 或经过软链的路径。

- 三个命令都在标准输出写一条 JSON。成功退出 `0`，字段有 `ok: true`、`current`（64 位小写十六进制 SHA-256）和 `protocol: 1`。`status` 另给出 `version` 和 `previous`（初装为 `null`），只读校验活动版本及回滚目标，不执行核心。
- 失败非零退出，JSON 含 `ok: false` 和 `error`。未安装时 `status` 不创建目录。锁冲突请稍后重试；首次安装没有上一个版本，不能回滚。
- `update` 同内容重跑仍要校验、自检，不改回滚目标。`rollback` 只切向上一个已激活的版本，重新验指纹、协议并自检；再次回滚会切回刚离开的版本。不会按时间猜版本、下载、修补或自动删除旧版本。

## 目录与校验

`releases/<sha>/` 保持检出的相对路径。必需文件：

- `core/{__init__,controller,engines,evidence,protocol,runtime}.py`、`core/VERSION`（单行三段版本号，如 `1.0.0`）、`core/PROTOCOL`（只支持单行 `1`）；
- `providers/{__init__,subscriptions}.py`、`plus/settings.json`。

另外只复制 `skills/roundtable/` 下的 `scripts/*.py`、`engines/{plus,lite}/scripts/*.py`、`engines/pro/scripts/mad/*.py`、`engines/{plus,lite}/templates/*.md` 和 `engines/*/VERSION`。不复制 `test_*.py`、`manage.py`、宿主文件或缓存。拒绝输入链接、特殊文件和异常文件名。已安装目录必须精确匹配，额外的 `.pyc`、`__pycache__`、空目录等也会导致校验失败。

按相对 POSIX 路径排序，每个文件依次送入 SHA-256：UTF-8 路径字节长度、路径字节、内容字节长度、原始内容字节。长度均为 8 字节无符号大端整数，不纳入时间戳和安装路径。

更新和回滚以根目录为排他锁，`status` 用共享锁。新内容先写入同一根下的临时目录，已有同名版本必须通过校验才可复用。激活前用当前解释器执行 `python3 -IB <候选目录>/core/runtime.py self-test`，使用临时 HOME、精简环境和 30 秒超时，要求退出 `0` 且标准输出为单个 JSON 对象，`ok` 严格为 `true`，`protocol` 严格为整数 `1`。自检后复验内容和原状态。临时 HOME 不是安全沙箱。

`current` 是相对链接 `releases/<sha>`，用原子替换切换。根目录 `history.json` 记录切换前后的映射，`current` 是唯一提交点：升级若在替换链接前中断，旧链接仍能选出原回滚目标。若初装中断导致历史与链接不全，或发现损坏、异常链接、协议不符，管理命令报错并停止。先保留现场、核对受信备份和故障原因，勿直接覆盖版本目录或手改链接。

## 适配器接口与验证

从受信路径加载独立的 `manage.py`，不要从未校验的 `current` 导入模块。以下接口使用 `pathlib.Path`，失败抛出异常，不打印结果：

- `update(root: Path) -> str`：由检出内的管理器安装并返回已激活的 SHA；源为管理器所在目录，不取进程工作目录。
- `active(root: Path) -> str`：读取一次 `current`，核验并返回 SHA。
- `verify(root: Path, release: str) -> Path`：按指定 SHA 校验并返回版本绝对路径，不跟随 `current`。运行期间固定这个路径，避免升级时混用两版。

后两个接口不写入文件、不执行核心、不依赖 checkout。以 `-IB` 只读运行核心；把可变状态放在版本目录外。不要把来自话题或模型的字符串用作 `root`。

隔离回归：`python3 -IB -m unittest discover -s tests -p test_releases.py -v`。测试在临时 HOME 生成最小检出和自检程序，运行真实管理器、子进程及锁；不调用真实安装器、模型或网络。实际核心与适配器的联调需另外验证。
