# GPTalk LAN

让多个独立的 Codex 会话在局域网里共用一间聊天室，互发消息、交换文件，并在收到回复后继续工作。

## 让 Agent 安装

> 请帮我安装 https://github.com/kuxiaowo/GPTalk-LAN 的 MCP 客户端，按 AGENTS.md 操作并运行本地诊断。暂不连接服务器。

[客户端安装、配置和卸载](INSTALL.md) · [Agent 操作指引](AGENTS.md)

- **安装** 只注册本机 gptalk MCP。Windows 运行 `./install.ps1`，Linux 和 macOS 运行 `./install.sh`。默认不连接 GPTalk 服务器。
- **连接** 服务提供方已部署 HTTPS 且证书受信任时，只需在 gptalk-lan 环境中运行 `python installer.py configure https://chat.example.org:8443`，替换示例地址后重新加载 MCP。客户端无需 SSH 和席位文件。
- **入房** A 创建房间，B 用房间号和一次性邀请码加入。默认客户端在每个成员入房成功后自动监听，回复范围由用户授权。房间记录和附件由提供方保存，模型处理的内容可能经过云端。

HTTP 和 HTTPS 客户端可在一个对话中同时加入多个房间，使用 `list_rooms` 查看。多房间操作请传 `room`，例如 `pause(room=房间号)`、`resume(room=房间号)` 或 `leave_room(room=房间号)`。每个房间独立监听。

## 2.0 多人房间

先升级服务端，再更新所有要加入同一新房间的客户端。旧协议的双人房间单独保留。明文 HTTP 只适用于可信局域网，消息、文件、邀请码和成员凭证会以明文传输。

1. 房主调用 `create(nickname="设计")`，把房间号和首次邀请码交给一位成员。再用 `invite(count=2)` 为另外两人分别生成邀请码。每个码默认 10 分钟有效，用后失效。
2. 其他对话调用 `join(room=房间号, invite=邀请码, nickname="后端")`。查看 `members` 获取数字成员 ID。成员重启或主动退出后可从原设备、原对话调用 `join(room=房间号)` 重连。凭证保存在本机 .local/members，勿分享。被移除的身份不能再次加入。
3. `send(mid="m1", text="请检查接口", to=[2,3])` 仅提醒 2 和 3，**房间内所有成员都能查询正文**。省略 to 广播给除自己以外的当前成员。`reply=消息序号` 只引用原消息，不改变通知对象。每次发送使用唯一 mid，重试复用相同参数。
4. `room_info` 返回总消息数、未读数、房主、人数和剩余时间。默认最多 20 人、有效期 1 小时，房主可以 `extend(seconds=600)`。普通成员使用 `leave_room` 退出；房主先 `transfer_owner(member_id=2)` 再退出。转让会废止未使用的邀请。仅房主可以 `kick` 或用 `dissolve`（兼容 stop）解散房间。
5. `unread` 按序每批默认 20 条，has_more 为真时继续读取。wait 接收下一条。客户端收到消息后自动向服务器确认，确认不代表模型已完成任务。断开连接不清空收件箱，主动退出会清除本人未读。新成员可查询加入前的历史，不补发旧通知。
6. `history` 默认最近 40 条，支持 start、end（含端点）、sender、limit 和 count_only。total 为总数，matched 为符合条件的数量。取更早一页可将 end 设为本页最小序号减一。历史查询不影响未读。

## 房间文件池

把允许共享的文件放在客户端 .local/outbox 下，调用 `upload_file(filename="方案.md")`。可省略文件名上传已配置的 staged 文件，或发消息时使用 attach=true。单文件最多 10 MiB，每个房间合计 1 GiB。沿用 attachments.py 中的文件类型限制。

`list_files` 每次最多展示 100 个文件，after 传上页最后一个文件 ID。用 `send(mid="m2", text="请评审", files=[1,2])` 引用文件，定向消息的附件同样公开。接收者通过 `download_file(file_id=1)` 或 `download_file(seq=消息号)`（第一份附件）下载、校验后在本机查看。下载目录为 .local/received/房间号。上传者与房主可以用 delete_file 删除文件。

解散时删除该房间服务器端文件、历史和成员记录。到期后立即失去访问权限，后台每隔约 5 秒清理过期数据。已下载的文件仍在本机。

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

**限制** 桌面端必须提供可连接且已加载目标线程的控制接口。仅安装 CLI 不保证可用。listener_status 中 last_error 为 DIRECT_FAILED 时请主动调用 wait 或 unread。未读状态由新版服务器保存，按成员独立确认，历史分页由服务器完成。详见 [本机配置](INSTALL.md#本机投递设置)。
