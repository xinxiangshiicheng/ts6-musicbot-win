# VIP Cookie 获取教程

本文档说明如何获取 Bilibili 和网易云音乐的 VIP cookie，以解锁更高音质。

**重要提示**:
- Cookie 是**可选的**，不填也能正常使用机器人（只是音质较低）
- Cookie 会过期，需要定期更新
- Cookie 包含你的登录凭证，**不要分享给他人**

---

## 一、Bilibili SESSDATA（解锁 Hi-Res/FLAC/杜比音效）

### 前提条件
- Bilibili 账号已开通**大会员**
- 使用 Edge 浏览器登录 bilibili.com

### 获取步骤

1. **打开 Edge 浏览器**，访问 https://www.bilibili.com 并**登录**

2. **按 F12** 打开开发者工具

3. **切换到 "应用程序" (Application) 选项卡**
   - 如果看不到这个选项卡，点击顶部 `>>` 展开更多选项卡

4. **左侧找到 "Cookie"** → 点击 `https://www.bilibili.com`

5. **在右侧的 cookie 列表中找到 `SESSDATA`**
   - 可以在顶部搜索框输入 `SESSDATA` 快速筛选

6. **双击 `SESSDATA` 的 "值" 列**，复制完整的值
   - 值是一串很长的字母数字组合，类似: `1a2b3c4d%2C1234567890%2Cabcdef*1`

7. **打开项目根目录的 `.env` 文件**，找到这一行:
   ```
   BILI_SESSDATA=
   ```
   在等号后面粘贴你复制的值:
   ```
   BILI_SESSDATA=1a2b3c4d%2C1234567890%2Cabcdef*1
   ```

8. **保存 `.env` 文件**，重启机器人

### 验证
在频道中发送 `!vip`，如果显示 `Bilibili: ✅ 大会员` 则配置成功。

### 音质等级

| 状态 | 最高音质 |
|------|----------|
| 未配置 SESSDATA | AAC 128kbps |
| SESSDATA 有效（非大会员） | AAC 192kbps |
| SESSDATA 有效（大会员） | FLAC 无损 / Dolby Audio |

### 注意事项
- SESSDATA 有效期通常为 **几个月**，过期后需要重新获取
- 如果修改了 Bilibili 密码，SESSDATA 会立即失效
- 大会员到期后，即使 SESSDATA 有效也无法获取 Hi-Res

---

## 二、网易云音乐 MUSIC_U（解锁 FLAC/320kbps）

### 前提条件
- 网易云音乐账号已开通 **VIP 或 SVIP**
- 使用 Edge 浏览器登录 music.163.com

### 获取步骤

1. **打开 Edge 浏览器**，访问 https://music.163.com 并**登录**

2. **按 F12** 打开开发者工具

3. **切换到 "应用程序" (Application) 选项卡**

4. **左侧找到 "Cookie"** → 点击 `https://music.163.com`

5. **在右侧的 cookie 列表中找到 `MUSIC_U`**
   - 可以在顶部搜索框输入 `MUSIC_U` 快速筛选

6. **双击 `MUSIC_U` 的 "值" 列**，复制完整的值
   - 值是一串很长的字母数字组合，类似: `a1b2c3d4e5f6g7h8i9j0...`

7. **打开项目根目录的 `.env` 文件**，找到这一行:
   ```
   NETEASE_MUSIC_U=
   ```
   在等号后面粘贴你复制的值:
   ```
   NETEASE_MUSIC_U=a1b2c3d4e5f6g7h8i9j0...
   ```

8. **保存 `.env` 文件**，重启机器人

### 验证
在频道中发送 `!vip`，如果显示 `网易云: ✅ VIP` 则配置成功。

### 音质等级

| 状态 | 最高音质 |
|------|----------|
| 未配置 MUSIC_U | AAC 128kbps（免费歌曲） |
| MUSIC_U 有效（非 VIP） | AAC 128kbps |
| MUSIC_U 有效（VIP） | AAC 320kbps / FLAC 无损 |
| MUSIC_U 有效（SVIP） | Hi-Res 高解析 |

### 注意事项
- MUSIC_U 有效期通常为 **一年**，过期后需要重新获取
- 如果修改了网易云密码，MUSIC_U 会立即失效
- VIP 到期后，即使 MUSIC_U 有效也无法获取无损音质

---

## 三、常见问题

### Q: Cookie 值复制不完整怎么办？
A: SESSDATA 和 MUSIC_U 都是很长的字符串，确保全部复制。可以在开发者工具中点击值，按 Ctrl+A 全选再 Ctrl+C 复制。

### Q: 填了 cookie 还是显示访客？
A: 检查以下几点:
1. cookie 值是否完整（没有多余的空格或换行）
2. 账号是否确实有 VIP/大会员
3. cookie 是否已过期（重新登录后再获取一次）
4. `.env` 文件修改后是否重启了机器人

### 账号与隐私

Cookie 可用于访问你的账号。仅使用自己的账号，并遵守平台使用条款。请勿将 .env、请求头、日志或带有登录信息的截图发到公开议题。凭据泄露时，请及时在对应平台撤销会话。

不配置 Cookie 也可以使用本地音乐和平台允许访客访问的内容。音质和曲目可用性取决于平台及账号权限。收藏、每日推荐、历史同步等功能可能需要登录。B 站历史同步可另外设置 BILI_BILI_JCT。QQ 音乐可配置 QQ_MUSIC_COOKIE 和 QQ_MUSIC_UIN。
