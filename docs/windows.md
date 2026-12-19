# Windows 运维说明

使用 agent_tasks.ps1 部署的任务请按 [AGENTS.md](../AGENTS.md) 管理。此页任务表对应旧版手动安装方式。

## 首次验证

1. 在项目根目录执行 `ffmpeg -version` 和 `.\.venv\Scripts\python.exe -m sounddevice`。确认输出设备列表里有 CABLE Input。TS 客户端麦克风选择 CABLE Output，并使用持续传输模式。
2. 将语音客户端连入目标频道。用 `start.bat` 启动，检查查询登录、频道加入和聊天监听日志。测试期间不要同时启动后台任务。
3. 用另一个客户端发送 `!help`。没有回复时分别检查 SSH 通知注册和 HTTP 消息发送权限，再检查频道 ID 与客户端昵称。
4. 将有权播放的短音频放入 `bot/music`，发送 `!play 文件名`。本地有声音、网络歌曲失败时，再检查外网访问、账号登录及媒体可用性。

## 配置与隐私

- `.env.example` 罗列常用参数。相对缓存路径从 bot 目录解析。音量范围为 0 到 100，重试间隔和时长均以秒为单位。
- HTTP WebQuery 默认端口 10081，SSH ServerQuery 默认端口 10012。不要将管理接口直接暴露到公网。SSH 连接未校验主机密钥，建议同机部署。凭据与音频客户端身份分别管理。
- 缓存可能包含媒体、曲目和播放记录。迁移机器前先停止机器人，按需单独备份 .env、bot/music 和 bot/cache。分享诊断信息前请删除账号、地址、查询凭据、Cookie 和媒体签名链接。
- 安装依赖会从 GitHub 下载固定提交的 [pyncm](https://github.com/zixing131/pyncm/tree/50bb29fa30fb59e81f3e2b39040741b3e0302956)，并检查 SHA-256。Node 辅助模块由 package-lock.json 锁定。

## 后台任务

| 操作 | 影响 |
| --- | --- |
| install_service.bat | 替换同名 MusicBot_Background 计划任务，登录时运行 |
| reinstall_service.bat | 删除 Background 和 AudioKeepAlive 两项任务，只重建 Background |
| setup_audio_keepalive.bat | 设置 RDP 断开事件触发器，可能把桌面切到物理控制台 |
| disable_audio_keepalive.bat | 暂停断开事件处理，保留计划任务 |
| setup_ts_qos.ps1 -Remove | 以管理员身份移除 TeamSpeak Voice EF 策略 |

可在任务计划程序里单独停止或删除对应任务。通过登录快捷方式启动的实例，可在 shell:startup 中移除对应快捷方式并关闭该实例。请勿批量结束其他 Python 进程。

本目录中的两个 .bat.txt 文件仅供排查旧环境。旧方案会取消会话超时并禁用工作站锁定，不建议运行。常规部署无需修改锁屏策略。
