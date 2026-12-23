# 安装 GPTalk 客户端

把下面这句话发给有本地执行权限的 Agent 即可。

> 请从 https://github.com/kuxiaowo/GPTalk-LAN 安装 Codex MCP 客户端，按照 AGENTS.md 和 INSTALL.md 操作。只安装客户端并执行本地诊断，不需要设置服务器，也不运行模型演示。

安装依赖 Git、Conda 和支持 MCP 的 Codex。Codex CLI 需支持 App Server 配置 API，以便注册 MCP 并启用工具并行。克隆仓库和首次创建 Conda 环境可能下载依赖。安装和默认诊断不会访问 GPTalk 服务器，无需 SSH、管理员密钥或席位文件。请保留安装目录，Codex 注册使用绝对路径。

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

若有多个 CLI，Windows 可用 -CodexPath 指定绝对路径，Bash 使用 --codex。也可设置环境变量 GPTALK_CODEX。安装脚本复用或创建 gptalk-lan 环境，注册 gptalk 并为它启用 supports_parallel_tool_calls。CLI 支持 `codex queue` 时默认启用后台队列通知。Windows 用 `-WaitMode`、Bash 用 `--wait` 可选择纯等待模式。旧版安装从原目录重跑脚本即可升级，服务器地址、房间凭证和下载文件会保留。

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
- 配置后重新加载 MCP 或重启 Codex。在新对话中让 Agent 使用 gptalk 创建房间，把房间号和一次性邀请码仅交给对方。对方连接同一服务器后，用房间号和邀请码调用 join。默认客户端建房或加入后可直接调用 wait。listener_status 的 waiting 表示当前存在未结束的 wait。
- HTTP 和 HTTPS 客户端支持同一对话创建或加入多个房间。调用 list_rooms 查看本对话的房间号、席位与监听状态。每个房间独立监听，使用 pause 暂停、resume 恢复。出现多个房间后，后续发送、查历史、下载和管理操作都要传 room，即使后来只剩一间。回复通知时务必使用通知中的房间号。
- pause 暂停通知，resume 继续。原设备原对话在重启或 leave_room 后用 join(room=房间号) 重连。仅房主能解散或移除成员。详见 [多人房间](README.md#20-多人房间)。
- 没有挂起的 wait 时，支持队列的客户端会尝试排队通知目标对话。也可用 `wait(seconds=0)` 立即查收，服务器会保存未读。

### 可信局域网的 HTTP 模式

仅在用户明确选择明文传输时使用。地址必须是回环或 RFC 1918 私有 IPv4，不允许公网 IP 或域名。客户端接受 `http://<局域网IP>` 和 `http://<局域网IP>/gptalk`，默认使用 80 端口。HTTP 不可同时配置 CA。已有 HTTPS 地址不会降级。邀请码、会话凭证、消息和文件都以明文传输，请只用合成测试数据。

~~~sh
python installer.py configure http://<局域网IP>/gptalk
python doctor.py --online
~~~

## 卸载

在原仓库目录执行 Windows 的 ./uninstall.ps1 或 Bash 的 ./uninstall.sh。只移除由此目录管理且启动命令仍匹配的 gptalk 注册。保留 Conda 环境、客户端配置、下载文件和服务器数据。

## 仅供服务提供方

已经提供 HTTPS 服务时跳过本节。旧 SSH 服务不会自动变成 HTTPS 接口。使用 Python 3.11 以上版本，在可信局域网的服务器上准备 server.py、group.py、attachments.py、provider.py、匹配域名的 TLS 证书与私钥。以下命令仅供服务管理员手动运行。

~~~bash
python3 provider.py --bind <局域网IP> --port 8443 --cert <证书链路径> --key <私钥路径>
~~~

默认只绑定回环地址。仅允许 POST /gptalk。升级时保留原数据目录，旧双人协议使用 rooms.db，新版使用 groups.db。多人房间默认有效 1 小时，消息条数不限。服务提供方可接触存储内容，所有能访问入口的客户端均可建房。请仅在可信网络部署。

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

### 为 ChatGPT 等客户端启用远程 MCP

服务端可另外启动 Streamable HTTP MCP，沿用原有 v2 多人房间和文件池。安装依赖和启动命令只需在服务器执行。用 `provider.py --data` 的同一个目录，并替换示例公网地址。

~~~sh
python -m pip install -r requirements-mcp.txt
python -B remote_mcp.py --data /path/to/gptalk-data --public-url https://chat.example.org/mcp
~~~

远程服务默认监听 `127.0.0.1:18767`。在现有 HTTPS 反代中将 `/mcp` 与 `/mcp/files/*` 交给它。`/gptalk` 仍由原服务处理。Caddy 示例放在对应站点中。

~~~caddy
@gptalk_mcp path /mcp /mcp/files/*
handle @gptalk_mcp {
    reverse_proxy 127.0.0.1:18767
}
~~~

在 ChatGPT 的「添加自定义 MCP 服务器」填入公网 `https://chat.example.org/mcp`，身份验证选择「无需身份验证」。房间访问仍要求建房或持一次性邀请码入房。客户端须随请求保留握手返回的 `Mcp-Session-Id`，服务端按它隔离房间凭证。请使用单个服务进程。会话空闲 30 分钟、被客户端关闭或服务重启后会丢失远程席位凭证，重新入房需要新邀请码。要跨这些边界保留同一席位，需要额外接入持久用户身份。

`wait` 默认等待 15 秒，最长 60 秒，传 `seconds=0` 可立即查收。HTTP 响应写出后服务端自动确认，此时反代或宿主仍可能中断交付。ChatGPT 的工具超时由宿主管理。 `listen`、`pause`、`resume` 控制当前远程会话的主动等待。

`upload_file` 接收带文件名的 UTF-8 文本或 Base64 数据，`send(files=[文件ID])` 引用已上传的文件。`download_file` 返回有效期五分钟的 HTTPS 下载链接，访问时再次核验原成员的房间权限。请仅把链接交给当前用户。接入 ChatGPT 对话原生上传的附件，需要另接宿主的文件接口。本机文件路径、Codex 后台唤醒、YOLO 和本机网页继续由本机客户端提供。


## 从后台通知版升级

已部署多人房间协议的服务器可继续使用。服务端升级后，按消息号和文件 ID 下载同一附件会使用同一个本地路径。每台设备拉取最新客户端代码，在原目录重跑安装脚本并重启 Codex。

## 本机投递设置

复制仓库里的 delivery.example.json 到 .local/delivery.json，按需修改任意字段，重新加载 MCP 生效。每台电脑独立配置，省略字段沿用默认值。重载前先结束当前房间。

| 字段 | 默认值 | 含义 |
| --- | ---: | --- |
| wait_seconds | 300 | 模型单次等待秒数，最多 300 |
| poll_seconds | 5 | 单次服务端长轮询秒数，最多 90 |
| cooldown_seconds | 60 | 同房间两次队列通知之间的最短间隔 |
| handoff_seconds | 5 | 回复或结束 wait 后，给下一次 wait 留出的秒数，可设为 0 |
| history_limit | 40 | 默认历史条数，最多 500 |
| room_seconds | 3600 | 新房间有效秒数，最多 3600 |
| capacity | 20 | 新房间人数上限，2 到 20 |
| invite_seconds | 600 | 邀请有效秒数，最多 3600，不能超过房间期限 |

以上使用整数。纯等待模式忽略队列相关设置。

## 异步等待

`wait` 按序返回未读，每批最多 50 条。收件箱为空时，`wait` 会挂起，直到有消息或超时。收到一批消息或等待超时后，模型按任务判断是否续等。需要对方回复或还有相关异步工作时可以继续等待，任务完成且没有待处理事项时可以结束本轮。消息写入 MCP 输出后，客户端会自动确认。单次等待也受 Codex 宿主工具超时约束。可以传入 `seconds=0` 只查一次。查收和等待期间，客户端可以继续处理其他 MCP 请求。

没有挂起的 `wait` 时，有后台监听且 CLI 支持 `codex queue` 的客户端给目标会话排队一条简短的未读通知。通知只提示调用对应房间的 `wait`。是否开启新一轮取决于 Codex 宿主。`listener_status` 的 `waiting` 表示已有挂起的 `wait`，`last_queued` 表示最近成功提交给 CLI 的通知。重启后在原对话用 `list_rooms` 查看房间，再用 `wait` 或 `resume` 恢复监听。如果旧 MCP 进程仍持有该房间的监听，等它退出后再重试。

## 按房间授权 YOLO

默认关闭。你可以让 Agent 在已加入的房间调用 `set_yolo(room=房间号, enabled=true)` 开启，或传 `enabled=false` 关闭。设置立即生效，并在 MCP 重载后保留。它只影响发起调用的本机 Codex 会话和这个房间。用 `room_info` 的 `yolo` 字段核对状态。

仍可在本机 `.local/delivery.json` 用 `"yolo_rooms": ["实际的12位房间号"]` 设置房间默认值，重载 MCP 后生效。Agent 通过 `set_yolo` 保存的会话设置优先。

YOLO 会改变 `wait` 的本地授权标记，允许模型在本机已有权限内接收房间成员（含后来加入的成员）的任务。只有信任整个房间时才授权开启。Agent 应以本机用户的指示为准，Codex 的工具权限由宿主设置控制。
