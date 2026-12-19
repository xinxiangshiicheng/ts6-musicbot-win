# TS6 Music Bot - Windows 版

Windows 上的 TeamSpeak 6 音乐机器人，支持多平台点歌、虚拟音频输出和 RDP 断线保活。

## 交给 AI 部署

将仓库链接发给能操作目标 Windows 主机的 AI，要求它先读 [AGENTS.md](AGENTS.md)。从以下两个只读命令开始，按 JSON 返回的缺项继续。完整流程覆盖依赖安装、配置、音频检测、联网验证、计划任务与回滚。

```powershell
python -B agent.py check
powershell.exe -NoProfile -NonInteractive -File scripts/agent_tasks.ps1 status
```

FFmpeg 可按需通过 winget 安装。[VB-CABLE 驱动](https://vb-audio.com/Cable/) 和 TeamSpeak 客户端仍需在目标桌面配置。请勿把密码、密钥或 Cookie 发到聊天中。

[查看维护记录](docs/history.md) · 2026 年 6 月至 12 月的本地开发历程，含各阶段源码和测试结果。

## ✨ 功能特性

- 🎵 **YouTube 播放** - 支持搜索关键词或直接粘贴链接
- 📺 **Bilibili 播放** - 支持 BV号、AV号、链接，提取视频音频
- 🎶 **网易云音乐** - 搜索和播放，支持歌词显示
- 🎤 **QQ 音乐** - 搜索和播放
- 📋 **播放队列** - 多人点歌，自动排队
- 🔊 **音量控制** - 实时调节音量

## 📋 前置要求

| 软件 | 说明 |
|------|------|
| **Python 3.10+** | 从 [python.org](https://www.python.org/downloads/) 下载，安装时勾选 "Add to PATH" |
| **FFmpeg** | 音频处理工具，用 `scoop install ffmpeg` 或 `choco install ffmpeg` 安装 |
| **VB-Audio Virtual Cable** | 免费虚拟音频设备，从 [vb-audio.com/Cable/](https://vb-audio.com/Cable/) 下载 |
| **TeamSpeak 6 客户端** | Windows 版，需要保持运行 |
| **TS6 服务器** | 需要开启 WebQuery (HTTP) 和 ServerQuery (SSH) |

## 🚀 快速开始

下载并解压源码，在项目根目录打开 PowerShell。推荐使用 Python 3.12。网易云播放记录辅助模块还需要 Node.js 和 npm。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm ci --ignore-scripts
if (!(Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

1. 在服务器端启用 SSH ServerQuery 与 HTTP WebQuery。为机器人分配独立查询账号，允许注册聊天通知、查询频道和客户端、发送消息及按需移动客户端。把账号密码和 API Key 填入本地 `.env`。HTTP 接口只在本机或可信网络使用。
2. 设置 `TS_CHANNEL`，同名频道可填 `TS_CHANNEL_ID` 指定目标。将语音客户端昵称设为 `TS_AUDIO_CLIENT_NICKNAME`，默认是 `MusicBotAudio`。自动重连只适用于本机 9987 端口和默认客户端安装路径。
3. 按下方步骤配置语音客户端，双击 `start.bat`。在目标频道发送 `!help` 验证消息，再用 `!play` 测试播放。按 Ctrl+C 停止。
4. 本地音乐放到 `bot/music/`。可选账号配置见 [Cookie 指南](docs/cookie_guide.md)。登录后，频道命令可能影响账号收藏和播放历史，请仅在受信任的频道使用。

### TeamSpeak 6 客户端设置

1. 打开 TeamSpeak 6 客户端
2. 进入 **设置** → **音频** → **麦克风**
3. 选择 `CABLE Output (VB-Audio Virtual Cable)` 作为麦克风设备
4. 关闭麦克风的自动增益（AGC）、降噪、回声消除、打字抑制和 VAD
5. 连接到你的 TS6 服务器，进入机器人所在的频道
6. 将机器人频道设为 `Opus Music`，质量 `10`

## 🎮 命令列表

在 TS6 频道聊天中输入以下命令：

### 播放命令

| 命令 | 说明 | 示例 |
|------|------|------|
| `!play <搜索词>` | 搜索并播放 YouTube | `!play 周杰伦 晴天` |
| `!play <URL>` | 直接播放链接 | `!play https://youtube.com/watch?v=xxx` |
| `!play <网易云单曲链接>` | 识别 `song?id=`、Hash/mobile/path 链接并使用网易云音源 | `!play https://music.163.com/song?id=1824454151` |
| `!play <QQ单曲链接>` | 识别 `songDetail/<songmid>` 或 `playsong?songmid=` | `!play https://y.qq.com/n/ryqq/songDetail/000PkQHA3lkTlH` |
| `!play <BV号>` | 直接播放 Bilibili 视频 | `!play BV1xx411c7mD` |
| `!bili <BV号/AV号>` | 专门播放 Bilibili | `!bili BV1xx411c7mD` |
| `!search <关键词> [netease/tencent/bili] [页码]` | 搜索网易云、QQ音乐或B站 | `!search 洛天依 bili` |
| `!search <关键词> tencent` | 搜索 QQ 音乐 | `!search 周杰伦 tencent` |
| `!page <next/prev/页码>` | 搜索结果翻页 | `!page next` |
| `!pick <序号>` | 选择搜索结果播放 | `!pick 3` |
| `!playlist <链接/ID>` | 解析网易云歌单，再用 `!pick all` 全部入队 | `!playlist 3778678` |

### 控制命令

| 命令 | 说明 |
|------|------|
| `!skip` | 跳过当前曲目 |
| `!pause` | 暂停并保存当前进度（暂停期间释放 FFmpeg） |
| `!resume` | 从保存的进度继续播放 |
| `!stop` | 停止播放并清空队列 |
| `!status` / `!np` | 查询播放中、已暂停、加载中或已停止状态 |
| `!queue` | 查看播放队列（前 10 首） |
| `!shuffle` / `!shuffle on` | 开启随机播放并打乱后续队列 |
| `!shuffle once` / `!queue shuffle` | 只打乱一次后续队列，不改变模式 |
| `!shuffle off` / `!shuffle status` | 关闭/查询随机播放状态 |
| `!np` | 显示当前播放的曲目 |
| `!vol <0-100>` | 调整音量 |
| `!seek <秒/mm:ss>` | 跳到指定进度；前缀 `+`/`-` 可相对跳转 |
| `!forward [秒]` / `!ff [秒]` | 快进，默认 30 秒 |
| `!back [秒]` / `!rewind [秒]` | 后退，默认 30 秒 |
| `!cache` | 查看 B站及其他远程歌曲缓存大小 |
| `!cache clear bili` | 删除 B站缓存 |
| `!cache clear other` | 删除其他下载源缓存 |
| `!cache clear all` / `!clearcache` | 删除全部远程歌曲缓存 |
| `!netstats` | 查看服务端平均 ping/丢包、带宽和当前频道编解码器 |
| `!lyric` | 手动显示当前歌曲完整分页歌词 |
| `!lyric auto on/off/status` | 自动歌词，提前翻页；日文歌有数据时显示罗马音 |
| `!daily loop/off/status` | 无限日推自动续播 / 关闭 / 状态 |
| `!like` / `!unlike` | 收藏/取消收藏当前网易云歌曲；也可跟单曲链接或 ID |
| `!move <频道名>` | 移动机器人到其他频道 |
| `!help` | 显示帮助信息 |

网易云歌单链接也可以直接交给 `!play`。机器人只会先读取歌单元数据，
`!pick all` 后在每首歌真正播放前刷新地址，不会一次性下载完整歌单。

QQ 音乐会把需要会员的搜索结果标为 `[VIP]`，并在入队前验证 CDN 文件是否真实可读。
如需 QQ 会员曲目，可选配置 `QQ_MUSIC_COOKIE`（完整 Cookie）和
`QQ_MUSIC_UIN`；免费曲目不需要这两项。

下载完成的远程歌曲会持久保存在 `bot/cache`，播放结束、跳歌和清空队列都不会删除。
B站使用视频 `bvid + cid` 作为缓存键，因此 BV号、AV号和完整链接指向同一分P时会复用同一个文件。
只有显式执行 `!cache clear ...` 才会删除远程缓存；该命令不会触碰 `music` 本地音乐目录，
正在播放的缓存文件也会保留到下一次清理。

网易云与 B站的历史上报按实际出声秒数计算，缓存命中也会正常上报。网易云同时发送
独立的 `startplay` / `play` 事件和桌面客户端 PLV/PLD 日志；本地审计记录保存在
`bot/cache/playback_history.sqlite3`，便于核对、限速补传和排查平台静默丢弃。
## 🔧 工作原理

```
用户发送命令 (!play / !search / !bili)
        │
        ▼
ChatListener (SSH ServerQuery, 端口 10012)
  └─ 接收 notifytextmessage 实时事件
        │
        ▼
CommandParser → 识别命令类型
  ├─ YouTube → yt-dlp 解析/下载
  ├─ Bilibili → yt-dlp 解析/下载
  ├─ 网易云 → pyncm API → 获取播放URL
  └─ QQ音乐 → 直接API调用 → 获取播放URL
        │
        ▼
AudioPlayer → FFmpeg → VB-Audio Virtual Cable
        │
        ▼
TS6 客户端捕获 CABLE Output 作为麦克风输入
  └─ 音频在语音频道中播放
        │
        ▼
WebQueryClient (HTTP WebQuery, 端口 10081)
  └─ 发送文本消息到频道
```

## ⚙️ 音频路由说明

本机器人使用 **VB-Audio Virtual Cable** 将 FFmpeg 的音频输出路由到 TeamSpeak：

1. **FFmpeg** 将音频写入 `CABLE Input`（虚拟音频输入设备）
2. **VB-Audio** 将音频传递到 `CABLE Output`（虚拟音频输出设备）
3. **TeamSpeak 6** 客户端将 `CABLE Output` 设置为麦克风输入
4. 音频在 TS6 语音频道中播放

Windows 默认按双声道 48 kHz 输出，可用 `.env` 中的 `AUDIO_CHANNELS=1` 改回单声道。
若 RDP 切换导致 WASAPI 端点短暂失效，播放器会重新枚举 VB-CABLE，并从接近原进度的位置继续。

### RDP 断开后保持音频

以下为旧版手动配置。新部署请按 [AGENTS.md](AGENTS.md) 使用托管任务，两种方式不要混用。

双击 `scripts\setup_audio_keepalive.bat` 并允许 UAC，以 SYSTEM 身份安装计划任务。它监听
`TerminalServices-LocalSessionManager/Operational` 的事件 24，读取事件中真正的
RDP `SessionID`，确认该会话里同时运行 TeamSpeak 和音乐机器人后，再用 `tscon`
转到控制台。日志保存在 `scripts\rdp_audio_keepalive.log`。

该方案会让音乐桌面留在物理控制台上；服务器若放在他人可接触的位置，应同时考虑物理访问安全。
计划任务无法运行时，仍可使用项目根目录的 `disconnect_rdp.bat` 安全断开。

保活脚本只处理“来源为远程 IP 且会话仍为 Disc”的断开事件，并使用 30 秒冷却避免
`tscon` 产生的事件递归触发。若任何时候出现 RDP 登录异常，通过 ToDesk/控制台双击
`scripts\disable_audio_keepalive.bat` 可立即停用动作，无需管理员权限；确认安全后可用
`scripts\enable_audio_keepalive.bat` 恢复。

### 公网音频 QoS

以管理员身份运行 `scripts\setup_ts_qos.bat`，会创建一条只匹配 `tsserver.exe` 的
UDP 9987 出站规则，并将语音包标记为 DSCP 46。路由器支持 DSCP/QoS 时可把 TeamSpeak
放进低延迟队列；路由器忽略 DSCP 时该规则不会代替带宽预留。

当前机器若同时运行 BT/网盘上传，应把它们的总上传上限设为实测上行的 70%–80%，至少为
TeamSpeak 和突发流量留下 2 Mbps。持续顶满上行会造成 UDP 抖动/丢包，即使音频频响本身正常，
外网听感仍可能表现为机器人声或碎音。

## 📁 项目结构

```
ts6-musicbot-win/
├── bot/
│   ├── main.py              # 主程序入口
│   ├── ts6/
│   │   ├── webquery.py      # WebQuery HTTP 客户端
│   │   └── chat_listener.py # SSH ServerQuery 监听器
│   ├── audio/
│   │   ├── player.py        # 音频播放器（FFmpeg → VB-Audio）
│   │   └── resolver.py      # URL 解析器（yt-dlp）
│   ├── sources/
│   │   ├── bilibili.py      # Bilibili 音频提取
│   │   └── netease.py       # 网易云/QQ音乐 API
│   └── commands/
│       └── parser.py        # 命令解析器
├── scripts/
│   ├── setup.ps1            # Windows 安装脚本
│   └── start.ps1            # Windows 启动脚本
├── .env.example             # 配置模板
├── requirements.txt         # Python 依赖
└── README.md                # 本文档
```

## ❓ 常见问题

### 机器人不响应命令
- 检查 SSH ServerQuery 配置是否正确
- 确保 ServerQuery 用户有 `b_virtualserver_notify_register` 权限
- 检查机器人是否在正确的频道中

### 没有声音
- 确认 VB-Audio Virtual Cable 已安装并重启过电脑
- 确认 TS6 客户端的麦克风设置为 `CABLE Output`
- 检查 FFmpeg 是否在 PATH 中：`ffmpeg -version`

### Bilibili 视频无法播放
- 某些视频可能有地区限制
- 尝试使用完整 URL 而非 BV号

### 网易云/QQ音乐搜索失败
- 检查网络连接
- 某些歌曲可能需要 VIP 才能获取播放链接

## 后台运行与测试

新部署使用 [代理任务管理入口](AGENTS.md)。下面的手动脚本供旧部署维护。

参阅 [Windows 运维说明](docs/windows.md) 了解排障步骤、后台任务的影响和移除方法。

- 首次启动请使用前台窗口。确认音频正常后，可用 `scripts/install_autostart.bat` 创建登录快捷方式，或用 `scripts/install_service.bat` 注册登录任务，二选一。静默启动日志位于 `bot/runtime.log`。
- `scripts/musicbot_watchdog.ps1` 仅适用于同时托管 TS 服务端的机器。它假定项目上一级有 `tsserver.exe`，会尝试启动服务端及 `MusicBot_Background` 任务。请先独立配置服务端凭据和端口访问范围。
- 计划任务可能以高权限运行。安装前确认普通用户无法改写脚本目录。TeamSpeak、VB-CABLE、FFmpeg 和音乐文件均需自行获取。
- 默认测试不连接真实 TS 服务器。集成测试会移动查询客户端并向频道发送消息，仅在隔离测试服上设置 `$env:TS_RUN_INTEGRATION='1'` 后运行。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

## 许可证与致谢

基于 [Reinharderino/ts6-musicbot](https://github.com/Reinharderino/ts6-musicbot/tree/1dc6be56044364693c4f34cfdecb1fc00e4627b8) 改造，Windows 版采用 [MIT 许可证](LICENSE)。第三方依赖、客户端、音频驱动和媒体内容各自保留原有许可。请仅播放有权使用的内容。
