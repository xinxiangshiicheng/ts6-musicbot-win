# TS6 Music Bot - Windows 安装脚本
# 以管理员权限运行 PowerShell 后执行此脚本

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  TS6 Music Bot - Windows 安装向导" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# 1. 检查 Python
Write-Host "[1/5] 检查 Python..." -ForegroundColor Yellow
try {
    $pythonVersion = python --version 2>&1
    Write-Host "  ? $pythonVersion" -ForegroundColor Green
} catch {
    Write-Host "  ? Python 未安装！" -ForegroundColor Red
    Write-Host "  请从 https://www.python.org/downloads/ 下载安装 Python 3.10+" -ForegroundColor Red
    Write-Host "  安装时务必勾选 'Add Python to PATH'" -ForegroundColor Red
    exit 1
}

# 2. 检查 pip
Write-Host "[2/5] 检查 pip..." -ForegroundColor Yellow
try {
    $pipVersion = pip --version 2>&1
    Write-Host "  ? $pipVersion" -ForegroundColor Green
} catch {
    Write-Host "  ? pip 未安装！" -ForegroundColor Red
    Write-Host "  请运行: python -m ensurepip --upgrade" -ForegroundColor Red
    exit 1
}

# 3. 检查 FFmpeg
Write-Host "[3/5] 检查 FFmpeg..." -ForegroundColor Yellow
try {
    $ffmpegVersion = ffmpeg -version 2>&1 | Select-Object -First 1
    Write-Host "  ? $ffmpegVersion" -ForegroundColor Green
} catch {
    Write-Host "  ? FFmpeg 未安装！" -ForegroundColor Red
    Write-Host ""
    Write-Host "  请安装 FFmpeg:" -ForegroundColor Yellow
    Write-Host "  方法1 (推荐): scoop install ffmpeg" -ForegroundColor White
    Write-Host "  方法2: choco install ffmpeg" -ForegroundColor White
    Write-Host "  方法3: 从 https://ffmpeg.org/download.html 下载并添加到 PATH" -ForegroundColor White
    Write-Host ""
    $continue = Read-Host "  是否继续安装？(y/n)"
    if ($continue -ne 'y') { exit 1 }
}

# 4. 检查 VB-Audio Virtual Cable
Write-Host "[4/5] 检查 VB-Audio Virtual Cable..." -ForegroundColor Yellow
Write-Host ""
Write-Host "  VB-Audio Virtual Cable 是必需的音频虚拟设备。" -ForegroundColor Yellow
Write-Host "  它将 FFmpeg 的音频输出路由到 TeamSpeak 6 客户端。" -ForegroundColor Yellow
Write-Host ""
Write-Host "  下载地址: https://vb-audio.com/Cable/" -ForegroundColor Cyan
Write-Host "  下载后解压，右键以管理员运行 'VBCABLE_Setup_x64.exe'" -ForegroundColor White
Write-Host "  安装后需要重启电脑。" -ForegroundColor White
Write-Host ""

$cableInstalled = Read-Host "  已安装 VB-Audio Virtual Cable？(y/n)"
if ($cableInstalled -ne 'y') {
    Write-Host "  请先安装 VB-Audio Virtual Cable 后再运行此脚本。" -ForegroundColor Red
    exit 1
}

# 5. 安装 Python 依赖
Write-Host "[5/5] 安装 Python 依赖..." -ForegroundColor Yellow
Set-Location bot
pip install -r requirements.txt
Set-Location ..
if ($LASTEXITCODE -eq 0) {
    Write-Host "  ? 依赖安装成功" -ForegroundColor Green
} else {
    Write-Host "  ? 依赖安装失败" -ForegroundColor Red
    exit 1
}

# 6. 创建配置文件
Write-Host ""
Write-Host "[完成] 创建配置文件..." -ForegroundColor Yellow
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "  ? 已创建 .env 配置文件" -ForegroundColor Green
    Write-Host ""
    Write-Host "  请编辑 .env 文件，填写你的 TeamSpeak 6 服务器信息:" -ForegroundColor Cyan
    Write-Host "  - TS_SERVER_HOST: 服务器地址" -ForegroundColor White
    Write-Host "  - TS_WEBQUERY_APIKEY: WebQuery API Key" -ForegroundColor White
    Write-Host "  - TS_QUERY_USERNAME: ServerQuery 用户名" -ForegroundColor White
    Write-Host "  - TS_QUERY_PASSWORD: ServerQuery 密码" -ForegroundColor White
} else {
    Write-Host "  ? .env 配置文件已存在" -ForegroundColor Green
}

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  安装完成！" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "下一步:" -ForegroundColor Yellow
Write-Host "  1. 编辑 .env 文件填写服务器配置" -ForegroundColor White
Write-Host "  2. 运行 .\scripts\start.ps1 启动机器人" -ForegroundColor White
Write-Host ""
