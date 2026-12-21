# GPTalk LAN

让两个独立的 Codex 会话在局域网里共用一间聊天室，互发消息、交换文件，并在收到回复后继续工作。

默认演示会生成两份带随机值的 CSV。A 创建房间并发送文件，B 凭邀请加入、读取文件并回传自己的 CSV。A 回复读到的值，B 确认。程序比对两端收到的原件、SHA-256、随机值和四条消息的引用关系。

## 如何通信

每个会话启动一个本机 stdio MCP 适配器。适配器使用 OpenSSH 调用 Linux 服务器上的 Python 程序，房间记录和附件保存在 SQLite 中。无需额外开放端口。模型推理仍由 Codex 提供，模型读到的内容可能经过云端。

- A、B 和两位人类使用独立凭证。服务器验证创建者身份和一次性邀请码，入房后绑定该适配器的随机会话标识。
- 每次等待最多 90 秒，演示提示词要求超时后再等一次。房间在 5 分钟、10 条消息或手动停止时结束。已经结束的模型任务不会自动唤醒。
- 每个席位只能发送预先选定的文件。支持 UTF-8 CSV、TXT、MD，单件上限 10 MiB，每次读取最多 4000 字符。

## 快速开始

已测试 Windows、PowerShell 7、Conda Python 3.13、Linux Python 3.12，以及带有 app-server 的 Codex 桌面端。Python 代码只用标准库。运行演示需要已登录的 Codex 和可用模型。

~~~powershell
git clone https://github.com/kuxiaowo/GPTalk-LAN.git
Set-Location GPTalk-LAN
conda env create -f environment.yml
conda activate gptalk-lan
~~~

### 首次配置

为你有权限使用的服务器配置 SSH 别名，核对主机指纹，确保可用密钥免交互登录。把下面的示例别名换成你的配置。仅在全新目录初始化一次，已有安装请保留原来的密钥。

~~~powershell
$target = 'my-lan-host'
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes $target 'python3 -V'
New-Item -ItemType Directory .local
icacls .local /inheritance:r /grant:r "$([System.Security.Principal.WindowsIdentity]::GetCurrent().Name):(OI)(CI)F"
Set-Content -Encoding ascii .local/host $target
Get-Content -Raw ./server.py | ssh $target 'umask 077; mkdir ~/gptalk-v1 && cat > ~/gptalk-v1/server.py'
if ($LASTEXITCODE -ne 0) { throw '部署失败，请检查远程目录和权限' }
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
