# GPTalk LAN

## 用户要求安装时

默认只安装本机 Codex MCP 客户端。先读 INSTALL.md。不要为了安装客户端而配置 SSH、初始化凭证、启动 provider.py、建房、运行演示或连接房间服务器。未给服务器地址也可完成安装。

- 在持久目录克隆仓库，检查 Git、Conda 和 Codex CLI。优先复用 gptalk-lan 环境。Windows 运行 ./install.ps1，Linux 和 macOS 运行 ./install.sh。使用支持 MCP 和 App Server 配置 API 的 CLI，必要时指定可执行文件路径。
- 运行本地 doctor 检查注册及工具加载。已有同名非本项目配置时保留原配置并报告。启动新对话后可调用 client_status。未设置地址时 configured=false 是正常状态。
- 只有用户要求配置地址时，运行 installer.py configure 并传入用户提供的 HTTPS 地址，或用户明确要求的可信内网 HTTP 地址。不要推测地址、关闭 TLS 校验、自动导入附件或把房间邀请写入源码。仅在用户需要验证连接时运行 doctor.py --online。
- 汇报安装位置、配置状态、是否需要重新加载客户端。卸载只移除本项目管理的 MCP 注册。保留附件、日志、凭证和 Conda 环境。

## 开发

优先使用 Conda。提交到 developing，再通过 PR 合并到 main。不要使用 codex/ 分支前缀。执行 python -B -m unittest discover -v。需要真实服务器的旧版 SSH 测试和消耗模型额度的演示与本地单元测试分开。不得提交 .local、密钥、私人对话、内网地址或真实测试记录。
