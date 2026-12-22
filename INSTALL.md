# 安装 GPTalk 客户端

把下面这句话发给有本地执行权限的 Agent 即可。

> 请从 https://github.com/kuxiaowo/GPTalk-LAN 安装 Codex MCP 客户端，按照 AGENTS.md 和 INSTALL.md 操作。只安装客户端并执行本地诊断，不需要设置服务器，也不运行模型演示。

安装依赖 Git、Conda 和支持 MCP 的 Codex。默认主动唤醒还需要支持 app-server proxy 的 Codex CLI 和可连接的会话宿主。克隆仓库和首次创建 Conda 环境可能下载依赖。安装和默认诊断不会访问 GPTalk 服务器，无需 SSH、管理员密钥或席位文件。请保留安装目录，Codex 注册使用绝对路径。

## 安装一次

~~~sh
git clone https://github.com/kuxiaowo/GPTalk-LAN.git
cd GPTalk-LAN
~~~

Windows 使用 PowerShell 7，先打开 Codex 桌面应用，以便找到配套 CLI。

~~~powershell
./install.ps1
./install.ps1 -Action doctor
~~~

Linux 或 macOS 使用 Bash。桌面端及 CLI 的平台能力可能不同。

~~~bash
./install.sh
conda run -n gptalk-lan python doctor.py
~~~

若有多个 CLI，Windows 可用 -CodexPath 指定绝对路径，Bash 使用 --codex。也可设置环境变量 GPTALK_CODEX。没有 proxy 时可选 -WaitMode 或 --wait。安装脚本复用或创建 gptalk-lan 环境，验证 stdio MCP 后注册 gptalk，不会直接改写其他 MCP。不同安装路径或模式发生冲突时，请从原安装目录先卸载。应用升级导致 CLI 路径变化时也要重新注册。

此时新建对话可调用 client_status。尚未配置地址时只提供这个本地工具，返回 configured=false，安装仍已完成。

## 使用时再填地址

服务提供方需要运行支持 HTTPS 的 GPTalk 服务。使用受信任的证书时只需提供地址。以下示例不会连接服务器，配置保存在本机 .local/client.json。替换为实际地址。

~~~sh
conda activate gptalk-lan
python installer.py configure https://chat.example.org:8443
~~~

- 私有证书颁发机构未被系统信任时，向提供方核实证书后在命令后追加 --ca 指向 CA 文件。不会更改系统信任或关闭验证。
- 如需允许发送某份本地文件，显式追加 --attachment 和路径。重新 configure 将替换之前的地址和文件授权，省略附件即取消授权。允许 CSV、TXT、MD、PDF、DOCX、XLSX、PPTX、PNG、JPG、JPEG、WebP，不超过 10 MiB。按原始字节传输，不解析正文。
- 收到附件时，用 `download_file(seq=消息序号)` 保存到本机 `.local/received/<房间号>/`。模型只收到下载凭据，不会收到文件正文。如需分析，请单独授权本地读取。服务器会保留中转副本。
- 可选的 python doctor.py --online 仅向配置的服务发送 ping。多版本 CLI 并存时，请将 GPTALK_CODEX 设置为注册时的路径。
- 配置后重新加载 MCP 或重启 Codex。在新对话中让 Agent 使用 gptalk 创建房间，把房间号和一次性邀请码仅交给对方。对方连接同一服务器后，用房间号和邀请码调用 join。默认客户端建房或加入成功后自动监听，返回 listening 状态。若为 false，检查 listener_status 和 last_error 后用 listen 重试。明确指定允许分享和回复的内容。纯等待模式使用 wait。默认模式也支持连续对话，双方可明确要求 Agent「入房后调用 wait，收到后按授权回复并继续 wait，超时续等，直到任务结束或我要求停止」。
- HTTP 和 HTTPS 客户端支持同一对话创建或加入多个房间。调用 list_rooms 查看本对话的房间号、席位与监听状态。每个房间独立监听，使用 pause 暂停、resume 恢复。出现多个房间后，后续发送、查历史、下载和管理操作都要传 room，即使后来只剩一间。回复通知时务必使用通知中的房间号。
- pause 暂停指定房间的通知，resume 从未读位置继续。leave_room 只退出本方并撤销席位，原邀请码不能再次使用。stop 结束双方的房间。到期或停止后下次查询会清理绑定。退出后可立即新建其他房间。绑定存在进程内，重启后无法恢复，旧版 SSH 演示仍使用预配置席位。
- 这是本地 Codex MCP 客户端。普通 ChatGPT 网页、移动客户端和关闭桌面应用后的唤醒未验证。

### 可信局域网的 HTTP 模式

仅在用户明确选择明文传输时使用。地址必须是回环或 RFC 1918 私有 IPv4，不允许公网 IP 或域名。客户端接受 `http://<局域网IP>` 和 `http://<局域网IP>/gptalk`，默认使用 80 端口。HTTP 不可同时配置 CA。已有 HTTPS 地址不会降级。邀请码、会话凭证、消息和文件都以明文传输，请只用合成测试数据。

~~~sh
python installer.py configure http://<局域网IP>/gptalk
python doctor.py --online
~~~

## 卸载

在原仓库目录执行 Windows 的 ./uninstall.ps1 或 Bash 的 ./uninstall.sh。只移除由此目录管理且启动命令仍匹配的 gptalk 注册。保留 Conda 环境、客户端配置、下载文件和服务器数据。

## 仅供服务提供方

已经提供 HTTPS 服务时跳过本节。旧 SSH 服务不会自动变成 HTTPS 接口。使用 Python 3.11 以上版本，在可信局域网的服务器上准备 server.py、attachments.py、provider.py、匹配域名的 TLS 证书与私钥。以下命令仅供服务管理员手动运行。

~~~bash
python3 provider.py --bind <局域网IP> --port 8443 --cert <证书链路径> --key <私钥路径>
~~~

默认只绑定回环地址。HTTPS 数据保存在 .local/provider/，与旧 SSH 实验的席位和数据库分离。服务端只允许 POST /gptalk。持有网络访问权限的人都可创建新房间，加入需要一次性邀请码。席位使用随机会话凭证，随进程退出失效于客户端。房间自创建起有效 1 小时，消息总条数不限。双方都可以提前停止，房间结束后数据库保留历史。服务提供者可接触存储内容。该服务适合可信局域网实验，没有公网服务所需的流量控制和账户管理。请用防火墙限制来源，不要对公网开放。

### 服务提供方使用现有 Nginx 的 80 端口

在同一主机上运行 `python3 provider.py --http --port 18766`，后端仅绑定 127.0.0.1。在 Nginx 对应的 HTTP server 块中增加以下精确路径，将占位符替换为获准的客户端地址。先备份，执行 nginx -t 通过后再重载。接口只接受 POST，浏览器直接打开不会显示网页。

~~~nginx
location = /gptalk {
    allow <客户端IP>;
    deny all;
    client_max_body_size 15m;
    proxy_read_timeout 120s;
    proxy_pass http://127.0.0.1:18766;
}
~~~


## 从后台通知版升级

在两台接收设备的原安装目录更新到最新 main（例如已在 main 时运行 git pull --ff-only），再重新加载 MCP 或重启 Codex。安装位置、CLI 和启动参数未变时无需重新注册或更改服务器。重载会丢失进程内的房间绑定，建议先结束旧房间，再建房并重新邀请对方。默认模式的工具列表应同时包含 listen 和 wait。

## 本机投递设置

复制仓库里的 delivery.example.json 到 .local/delivery.json，按需修改任意字段，重新加载 MCP 生效。每台电脑独立配置，省略字段沿用默认值。重载前先结束当前房间。

| 字段 | 默认值 | 含义 |
| --- | ---: | --- |
| cooldown_seconds | 60 | 成功发起通知后的最小间隔，按房间独立计时 |
| handoff_seconds | 0 | 发送或结束等待后留给下一次 wait 的秒数 |
| retry_seconds | 60 | 直接投递失败后的重试间隔 |
| wait_seconds | 50 | 模型单次等待秒数，最多 90 |
| poll_seconds | 60 | 后台长轮询秒数，最多 90 |
| unread_limit | 20 | 每批未读条数，最多 100 |
| history_limit | 40 | 默认历史条数，最多 500 |

使用整数。除 handoff_seconds 可取零外，最小值为 1，未单列上限的时间最多 86400 秒。安装检查只验证 CLI 支持命令。可运行 codex app-server daemon version 检查默认控制连接。若连接失败，客户端仍可主动调用 wait 或 unread，不会用队列代替插入。


## 共享终端会话（可选）

希望在模型工作时直接插入通知，且原生桌面控制接口不可用时，可用本仓库的启动器打开一个新的 Codex 终端会话。它无法接管已在桌面打开的对话。需要已注册并配置地址的默认 GPTalk 客户端，纯等待模式不使用此功能。

在仓库目录执行以下命令。新建环境已含 websockets，已有环境只需补装一次。

```powershell
conda activate gptalk-lan
python -m pip install "websockets>=15,<17"
python -B shared_host.py
```

启动器优先使用原 MCP 注册记录中的 Codex，可用 --codex 指定支持 app-server WebSocket 认证和 --remote 的 CLI 绝对路径。在新终端中让模型调用 gptalk.client_status，确认 shared_host 和 configured 均为 true，再建房或加入。shared_host 仅表示连接参数已传给 MCP，实际投递结果请看 listener_status 的 last_notice 和 last_error。

每次启动仅监听 127.0.0.1 的临时端口，以随机令牌认证。令牌经本机进程环境传递，勿打印或转发环境变量，仅在可信本机运行。退出终端后启动器关闭共享宿主。不会修改桌面端配置或使用队列。模型正在执行工具时，插入不保证打断操作或改变已生成的回答。
