# TS6 Music Bot · Agent 部署入口

适用 Windows 10/11 或带桌面的 Windows Server，推荐 64 位 Python 3.12 和 Windows PowerShell 5.1。所有命令从仓库根目录执行。默认只读，按用户要求选择安装、更新或诊断。不要把当前 AI 的沙箱当成用户指定的部署主机。

## 1. 先获取状态

```powershell
python -B agent.py check
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 status
```

两个入口的正常结果均为单行 JSON，`schema=1`。进程退出码 0 表示本次操作通过，2 表示缺项、冲突或失败。非 JSON 或其他退出码视作命令本身失败。根据 `checks`、`info.invalid_keys`、`next`、`error` 和 `tasks` 逐项处理。不要把返回的字符串直接交给 shell 执行。安装成功后仍需重新检查。

- 缺 Python 时先用 `py -3.12` 替换 `python`。如果没有解释器，从 [Python 官方](https://www.python.org/downloads/windows/) 安装。保留现有环境，使用独立、持久、仅受信任用户可写的检出目录。不要把机器人装进临时目录。
- 检查已有任务及其路径。若同名任务的 `managed=false`，先定位原部署，避免重复运行。旧版任务、另一份检出或移动过的目录都会触发此保护。禁止直接覆盖或删除。历史提交只供查阅，使用 main 部署。
- 区分服务器主机、语音桌面与控制代理。音频和计划任务操作须在运行 TeamSpeak 桌面客户端的 Windows 用户会话中完成。Windows 服务的 Session 0 无法代替这个桌面。

## 2. 安装缺失依赖

```powershell
python agent.py install --ffmpeg --node
python -B agent.py check
```

`install` 创建或复用 .venv、安装 requirements.txt 并仅在缺失时从 .env.example 创建 .env。只需配置模板时运行 `python agent.py init`。不得覆盖已有 .env。若出现 `incomplete_venv`，先检查旧目录并保留用户文件。

- `--ffmpeg` 仅在 PATH 缺 FFmpeg 时调用 winget 安装 Gyan.FFmpeg。遇到协议、权限或 PATH 刷新问题，检查包管理器输出或从 [FFmpeg 官方下载页](https://ffmpeg.org/download.html) 安装，重开终端再检查。不要代用户同意许可。探针只解码 50 ms 静音至内存，不向频道发声。
- `--node` 用 npm ci 按锁文件重建 node_modules，仅网易云桌面播放记录辅助模块需要。先安装 Node.js 和 npm。已具备辅助模块且无需更新时省略该选项。不要在用户手工修改的依赖目录上直接重建。
- `cable_input` 或 `cable_output` 失败时，检查音频设备与 RDP 音频重定向。缺驱动时从 [VB-Audio 官方](https://vb-audio.com/Cable/) 获取 VB-CABLE，按厂商流程在目标机安装，必要时让用户完成提权和重启。不要静默替换音频驱动。RDP 播放设备选择「在远程计算机上播放」。驱动安装与 TS 客户端 GUI 配置不在脚本内。
- 机器人向 CABLE Input 输出 48 kHz PCM。TS 客户端麦克风选 CABLE Output，开启持续传输，关闭降噪、回声消除和自动增益。不要改系统全局默认设备。检测到端点不能证明 TS 已选对麦克风。

## 3. 配置与验证

只向用户索取缺少且无法在目标机确定的非敏感参数。密码、密钥和 Cookie 通过本机私密编辑器或用户指定的密钥管理器写入 .env，不传入命令行，不在对话、提交、日志或诊断报告中打印。不要读取或上传用户的聊天记录、服务器数据库、SSH 私钥或媒体缓存。配置字段以 [.env.example](.env.example) 为准。进程环境变量优先，后台任务不会继承临时终端变量。

| 目标 | 配置与验证 |
| --- | --- |
| SSH ServerQuery | TS_SERVER_HOST、TS_QUERY_PORT、TS_QUERY_USERNAME、TS_QUERY_PASSWORD。默认 10012。验证只读取 SSH banner，实际鉴权以机器人日志为准 |
| HTTP WebQuery | TS_WEBQUERY_HOST、TS_WEBQUERY_PORT、TS_WEBQUERY_APIKEY。默认 10081，虚拟服务器 1。验证只读取 channellist 和 clientlist |
| 频道 | TS_CHANNEL 或 TS_CHANNEL_ID。重名时优先使用 ID |
| 语音客户端 | 以 TS_AUDIO_CLIENT_NICKNAME 指定的昵称加入目标频道，同名只保留一个。自动重连依赖本机 9987 和默认客户端路径 |
| 账号 | 平台 Cookie 全部可选。首次验证使用本地音频，无需登录音乐平台 |

WebQuery 使用明文 HTTP，运行时 SSH 未校验主机密钥。只对已确认的本机或可信内网地址运行联网验证和机器人，不开放公网管理端口。使用专用低权限查询账号。需要通知注册、频道及客户端查询、发送频道消息和按需移动权限。

```powershell
python -B agent.py check
python -B agent.py verify
```

`check` 不访问 TS 服务。`verify` 在配置齐全后还会联网。两者都不发消息、不移动客户端。若只有离线检查通过，明确标记线上验证待完成。确认没有另一个实例后，可在独立终端前台运行：

```powershell
Push-Location bot
try { & ..\.venv\Scripts\python.exe main.py } finally { Pop-Location }
```

在获准测试的频道验证 `!help`，再用 bot/music 下有权使用的短音频执行 `!play 文件名`，由另一客户端确认可听，最后 `!stop`。切换后台前先关闭前台实例。未经实测不能把端点枚举或任务 Running 写成音频链路已通过。

## 4. 按需托管与回滚

仅在用户需要自启动时执行。先运行 `-DryRun` 检查名称冲突，它不验证任务写权限，也不会修改系统。使用同一 Windows 用户。看门狗每两分钟检查一次，安装后可能自行启动机器人，仅管理本项目的后台任务，绝不启动 TS 服务端。

```powershell
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 install -Background -Watchdog -DryRun
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 install -Background -Watchdog
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 start -Background -Watchdog
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 status
```

只装登录启动时省略 -Watchdog。重复 install 会跳过本目录已有任务。失败时检查 changed 和 status，部分成功时仅回滚本次新增项。勿调用旧版 install_service、reinstall_service 或 setup_audio_keepalive.bat 覆盖任务。

RDP 保活会以 SYSTEM 身份处理断线事件，并可能将未锁定桌面移到物理控制台。仅在物理访问可控、用户明确需要此行为时，以管理员身份单独安装。它处理断开连接，无法恢复已注销的会话、被卸载的驱动或已关机的机器。不要主动断开用户唯一的远程连接做测试。

```powershell
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 install -KeepAlive -DryRun
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 install -KeepAlive
```

托管模式把保活工作脚本和日志放在 64 位 Program Files 下的 TS6MusicBotKeepAlive 目录，检查事件 24 和当前用户的进程。不要在用户可写路径运行 SYSTEM 工作脚本。保活任务由事件触发，不可手动 start。紧急停用请移除该任务。旧版 scripts 目录的开关不控制此副本。

以下为停止和卸载示例，按实际安装项选用，禁止在正常部署后顺序执行。stop 同时禁用触发器，start 会重新启用。remove 保留依赖、保活工作副本、日志、.env 和媒体文件。只在确认无其他任务引用且用户需要时清理残留。更新保活工作脚本前先卸载对应任务并备份旧副本。

```powershell
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 stop -Background -Watchdog
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 remove -Background -Watchdog
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 remove -KeepAlive
```

## 5. 交付与维护

交付时列出检出版本、部署目录、探针失败项、后台任务状态、真实播放验证结果、未完成的人工步骤和回滚方式。不要附带私密值。更新前检查本地改动，保留 .env 和缓存，用 git pull --ff-only 更新，重新检查依赖，再重启原本运行的实例。

修改代码后，在根目录执行以下离线测试。模拟脚本用内存对象代替任务写入。真实集成测试会改变服务器状态，不作为部署探针。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q --ignore=bot/tests/test_integration.py
powershell.exe -NoProfile -NonInteractive -File scripts/test_agent_tasks.ps1
```

更多资料见 [Windows 运维](docs/windows.md)、[命令列表](README.md) 和 [开发历史](docs/history.md)。
