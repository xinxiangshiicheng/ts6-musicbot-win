# Windows 版维护记录

2026 年 6 月留存了本地音乐扫描与 Windows 安装脚本。8 月起有连续的代码补丁可供还原，涵盖队列、音源、歌词和语音连接等改动。12 月 19 日首次公开到 GitHub，随后补录了下表中的开发记录。

## 如何阅读

- 点击每项改动可查看对应提交。作者时间取自原始补丁时间或同组文件最后修改时间，按北京时间列出。提交时间记录实际补录操作。早期日期不代表当时已经公开发布。
- 18 组 Python 快照从本地源文件和补丁反向还原，以阶段为单位整理。其余 6 组来自留存的源码或脚本，6 月只有部分文件。没有足够证据还原的中间状态、短期试验和已撤销的改动未单独提交。
- 表中数字为补录时在 Windows、Python 3.12 上重新运行各阶段离线测试的通过数。横线表示只整理了留存文件。没有连接真实服务器，也没有验证每个旧版的音频设备和在线音源。
- 已清理凭据、分享链接参数和本机标识。测试配置、集成测试保护、许可证和说明在整理时统一补入，部分脚本采用脱敏后的公开版本。历史快照供查阅，部署请使用 [当前主分支](../README.md)。

## 时间线

| 本地开发时间 | 恢复的内容 | 通过测试数 |
| --- | --- | --- |
| 2026-06-26 22:27 | [留存的本地音乐扫描模块和 Windows 安装启动脚本（局部）](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/efaa9fee242465b65915d585c01c32f31d4eed65) | — |
| 2026-08-09 01:00 | [重构播放队列，完善进度控制、歌单解析和选歌测试](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/4f7759f5d68a020d67a6b86e6009d36e1f71ab82) | 40 |
| 2026-08-09 18:47 | [持久化远程音频缓存，支持命中缓存后直接播放](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/23397e059def6b000e4f8d56747feff59061b1d8) | 49 |
| 2026-08-09 19:59 | [恢复失效的 Windows 音频设备，增加网络统计命令](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/88903a39809768f2e6f32d3ce0352b5e72adfe9b) | 51 |
| 2026-08-09 20:14 | [为 TeamSpeak 语音流量配置可移除的 QoS 策略](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/1d58d72e82213f04aa0f578c3b3933c8cac5ee02) | — |
| 2026-08-11 19:17 | [加入队列随机播放与单次打乱](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/84e2da8d10c1fc17c91cd1bc8f52789b7fb14945) | 57 |
| 2026-08-11 19:34 | [区分网易云歌单、单曲和 QQ 音乐分享链接](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/d26b2d8043d021d68738a6a43d5b5e5931bf184e) | 74 |
| 2026-08-11 20:17 | [留存 RDP 断开事件处理脚本和保活开关](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/3b4c70e602a11a6f41d06849126e12e363739b16) | — |
| 2026-08-19 02:34 | [按 UTF-8 字节限制分页显示歌词与 Markdown 消息](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/671eff14a68eb23b49fdaa6ea3f8cc917cde7150) | 91 |
| 2026-08-20 22:48 | [按频道 ID 协调移动查询会话和语音客户端](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/0d7a60bdfea5a6812aba55f58e3d100c1937247f) | 94 |
| 2026-08-24 21:04 | [扩展 B 站视频识别和每日推荐选歌](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/f37c3ab47790d0a39640a8aab52c5a29c16a21f2) | 105 |
| 2026-08-27 22:07 | [修复聊天通知丢失和查询会话频道漂移](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/2f4fb99184a3710b83d3860fc7e11da31558718c) | 107 |
| 2026-08-29 19:37 | [记录实际播放时长，加入跨平台搜索翻页与收藏操作](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/8701f0aaebee0a0935066c42ec03cfbff5342cf2) | 111 |
| 2026-08-29 20:02 | [增加每日推荐连续播放及媒体地址失效重试](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/d60f08f6306127158342fdd87cff8f794b5aefd9) | 117 |
| 2026-08-29 20:35 | [自动歌词提前翻页并匹配罗马音](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/9159ab099a6ec803661b13babb7ae869452332ba) | 119 |
| 2026-08-30 03:29 | [容忍歌词时间戳偏差，调整歌词卡片排版](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/7e957acc9d64a4519185426cfd2ee840c0a834ba) | 121 |
| 2026-10-26 22:46 | [补查歌单中缺失的歌曲与歌手名称](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/2b2383a44530eb0e940028e13abfe256037fbaf7) | 123 |
| 2026-10-26 23:00 | [报告播放失败并为 WDM-KS 使用回调输出](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/e6bb75b1b6a83d6ddf4e4287f4584daee8890577) | 123 |
| 2026-11-02 23:40 | [留存后台任务看门狗脚本（移除管理员密码）](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/a0e81b0466b989bfdad1ac592af7c690c8ac51f8) | — |
| 2026-11-06 22:36 | [加入隐藏窗口启动辅助脚本](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/a987001e4679a8c9aa18c91f56f59724bcf66af0) | — |
| 2026-11-08 21:58 | [停用旧版断开任务中的音频设备重置](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/5a9260e4282873908195becd58c9a9430d2a6198) | — |
| 2026-11-08 22:13 | [在远程桌面会话切换后恢复本机语音客户端](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/1dd48a0b82311e7f7cab2ceaf0ee0247bf59383c) | 127 |
| 2026-11-20 22:25 | [实时核对网易云登录状态并细分不可播放原因](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/d0355608b5d6d7c491edaf563eb1f4f7059d586f) | 130 |
| 2026-12-04 16:41 | [仅在语音客户端离线时重连，避免重复启动](https://github.com/xinxiangshiicheng/ts6-musicbot-win/commit/4a3572953e3f03e7999c6ff63edf527476795799) | 129 |
