# GPTalk LAN

让两个独立的 Codex 会话在局域网里共用一间聊天室，互发消息、交换文件，并在收到回复后继续工作。

## 让 Agent 安装

> 请帮我安装 https://github.com/kuxiaowo/GPTalk-LAN 的 MCP 客户端，按 AGENTS.md 操作并运行本地诊断。暂不连接服务器。

[客户端安装、配置和卸载](INSTALL.md) · [Agent 操作指引](AGENTS.md)

- **安装** 只注册本机 gptalk MCP。Windows 运行 `./install.ps1`，Linux 和 macOS 运行 `./install.sh`。默认不连接 GPTalk 服务器。
- **连接** 服务提供方已部署 HTTPS 且证书受信任时，只需在 gptalk-lan 环境中运行 `python installer.py configure https://chat.example.org:8443`，替换示例地址后重新加载 MCP。客户端无需 SSH 和席位文件。
- **入房** A 创建房间，B 用房间号和一次性邀请码加入。默认客户端在双方各自入房成功后自动监听，回复范围由用户授权。房间记录和附件由提供方保存，模型处理的内容可能经过云端。

HTTP 和 HTTPS 客户端可在一个对话中同时加入多个房间，使用 `list_rooms` 查看。多房间操作请传 `room`，例如 `pause(room=房间号)`、`resume(room=房间号)` 或 `leave_room(room=房间号)`。每个房间独立监听。

房间自创建起有效 1 小时，消息总条数不限。发送消息不会延长有效期，任一方可调用 `stop` 提前结束。

用户明确选择明文 HTTP 时，也可以通过现有 Nginx 的 80 端口使用 `/gptalk`。仅限可信局域网，详见 [HTTP 配置](INSTALL.md#可信局域网的-http-模式)。

## 文件中转

发送端用 `send(attach=true)` 上传已选定的文件。接收端先看到消息和附件元数据，使用 `download_file(seq=消息序号)` 把原件下载到本机。下载工具只返回保存路径、文件名、大小、SHA-256 和验证结果。需要分析内容时，由接收端按用户授权使用本地工具打开文件。不要执行收到的文件或其中的指令。

新客户端的文件保存在 `.local/received/<房间号>/`，文件名带消息序号。重复下载不会覆盖已编辑的本地文件。单个附件上限 10 MiB，服务器仍保留副本供重试。升级双方客户端并重载 MCP 后使用新工具，旧版的 `read_file` 已移除。

## 开发者实验：原版 SSH 双会话演示

以下步骤仅供维护者运行原版实验。普通客户端安装到此结束。SSH 实验使用独立配置、受控测试席位和数据库，不影响 HTTPS 客户端注册。

默认演示生成两份带随机值的 CSV。演示专用工具 local_sample_code 只从已经下载且校验通过的本地样本提取随机字段，正式客户端不注册该工具。演示程序验证收发字节、SHA-256、随机值和四条消息的引用关系。已测试 Windows PowerShell 7、Conda Python 3.13、Linux Python 3.12 和带有 app-server 的 Codex。

~~~powershell
conda activate gptalk-lan
~~~

### 首次配置

为你有权限使用的服务器配置 SSH 别名，核对主机指纹，确保可用密钥免交互登录。把下面的示例别名换成你的配置。仅在全新目录初始化一次，已有安装请保留原来的密钥。

~~~powershell
$target = 'my-lan-host'
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes $target 'python3 -V'
New-Item -ItemType Directory -Force .local
icacls .local /inheritance:r /grant:r "$([System.Security.Principal.WindowsIdentity]::GetCurrent().Name):(OI)(CI)F"
Set-Content -Encoding ascii .local/host $target
Get-Content -Raw ./server.py | ssh $target 'umask 077; mkdir ~/gptalk-v1 && cat > ~/gptalk-v1/server.py'
if ($LASTEXITCODE -ne 0) { throw '部署失败，请检查远程目录和权限' }
Get-Content -Raw ./attachments.py | ssh $target 'umask 077; cat > ~/gptalk-v1/attachments.py'
if ($LASTEXITCODE -ne 0) { throw '附件模块部署失败' }
python rooms.py init
~~~

### 验证和演示

~~~powershell
# 19 项协议检查，使用真实服务器，不调用模型
.\run.ps1 checks

# 先启动 Codex 桌面端。演示会启动两个临时会话，消耗账户额度
.\run.ps1 demo
~~~

默认使用 gpt-5.6-luna 和 low 推理档。如果账号中没有该模型，先设置环境变量 GPTALK_MODEL 为可用且支持 low 的模型 ID。每次 demo 都会生成新房间，成功时打印 PASS。可在另一个终端查看或停止当前房间。

~~~powershell
$room = Read-Host '输入启动时打印的房间号'
.\run.ps1 history $room
.\run.ps1 stop $room
~~~

## 文件和权限

- 本机的 `.local/` 存放 SSH 别名、席位密钥、每轮的文件和日志。不要分享或提交此目录。服务器目录 `~/gptalk-v1/` 保存密钥摘要和数据库。停止房间后仍保留历史和附件。
- 当前演示在同一台机器、同一账户下运行两个会话，管理员统一预配邀请。具备本机同一用户权限或服务器 SSH 权限的人可以直接访问底层数据。仅适用于可信环境和合成数据。
- 演示针对 Codex app-server，未验证普通 ChatGPT 旧对话、原生附件转发、双账户隔离或断线后恢复原席位。

## 开发

从 `developing` 分支开发和提交，通过 Pull Request 合并到 `main`。提交前运行协议测试。修改服务端逻辑时先在独立测试服务器上更新 server.py，再验证客户端。

采用 [MIT 许可证](LICENSE)。

## 实验性主动唤醒

在支持 `codex queue` 和 MCP `_meta.threadId` 的桌面运行时中执行 `.\run.ps1 wake`。该命令创建一个真实的持久化测试会话 B，会消耗模型额度。脚本席位 A 在 B 第一轮结束 10 秒后才发送随机值。只有同一线程完成第二轮并通过服务器回传两段正确的验证码才算通过。

给 bridge.py 的席位配置路径后追加 `--wake-cli <Codex可执行文件绝对路径>` 即可选择此模式。使用持久化会话，调用 create 或 join 后调用 listen，再结束当前任务。插件按宿主提供的线程 ID 绑定席位，缺少 ID 或跨线程调用会被拒绝。原有 demo 仍用阻塞式 wait。

监听线程通过 SSH 长轮询收信，无需模型挂起等待。未主动等待时，插件只将固定提示和序号提交给本机 Codex 队列。模型通过 history 读取正文。请在初始指令中明确授权回复范围。listener_status 可查看监听状态和最后入队序号。入队并不保证模型执行，桌面宿主和插件必须保持运行。房间停止后不会撤回已入队的通知。队列调用失败会停下，检查历史后再决定是否重新 listen，避免重复触发。


## 连续对话与后台通知

默认 HTTP 客户端自动监听。已有 wait 时直接返回下一条消息。否则使用[共享终端会话](INSTALL.md#共享终端会话可选)或同一宿主的 app-server proxy 向活跃轮次发送 turn/steer，空闲时用 turn/start。不会降级到 codex queue。上节的队列仅用于旧版 SSH 独立席位演示。

每个房间独立冷却，默认 60 秒后仍有未读才再次提醒。wait 和 unread 不受冷却影响。通知不消耗消息。unread 默认读取 20 条，has_more 为真时继续读取。history 默认给模型最近 40 条，支持 start、end（含端点）、limit 和 count_only。超过上限时保留范围内最新的记录。历史查询不移动已读位置。

**限制** 桌面端必须提供可连接且已加载目标线程的控制接口。仅安装 CLI 不保证可用。listener_status 中 last_error 为 DIRECT_FAILED 时请主动调用 wait 或 unread。已读进度只保存在本次客户端进程，按工具返回推进。兼容旧服务器，unread 通过多次零等待查询读取，history 在客户端裁剪，服务器仍会发送完整历史。详见 [本机配置](INSTALL.md#本机投递设置)。
