# TS6 Music Bot - Windows 启动脚本

Write-Host "========================================" -ForegroundColor Cyan
Write-Host "  TS6 Music Bot - 启动中..." -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# 检查 .env 文件
if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
        Copy-Item ".env.example" ".env"
        Write-Host "  ? 已从 .env.example 创建 .env 配置文件" -ForegroundColor Yellow
        Write-Host "  请编辑 .env 文件填写服务器配置后重新运行" -ForegroundColor Yellow
        exit 1
    }
    Write-Host "? 未找到 .env 配置文件！" -ForegroundColor Red
    Write-Host "  请先运行 .\scripts\setup.ps1 进行安装" -ForegroundColor Yellow
    exit 1
}

# 检查 FFmpeg
try {
    $null = ffmpeg -version 2>&1
    Write-Host "  ? FFmpeg 已就绪" -ForegroundColor Green
} catch {
    Write-Host "  ? FFmpeg 未安装！" -ForegroundColor Red
    Write-Host "  请运行: scoop install ffmpeg" -ForegroundColor Yellow
    exit 1
}

# 检查 Python 依赖
try {
    $null = python -c "import aiohttp, asyncssh, yt_dlp" 2>&1
    Write-Host "  ? Python 依赖已就绪" -ForegroundColor Green
} catch {
    Write-Host "  ? Python 依赖未安装！" -ForegroundColor Red
    Write-Host "  请运行: pip install -r requirements.txt" -ForegroundColor Yellow
    exit 1
}

Write-Host ""
Write-Host "  提示: 请确保 VB-Audio Virtual Cable 已启用" -ForegroundColor Yellow
Write-Host "  TeamSpeak 6 客户端需要设置麦克风为 'CABLE Output'" -ForegroundColor Yellow
Write-Host ""
Write-Host "  按 Ctrl+C 停止机器人" -ForegroundColor Gray
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""

# 启动机器人
Set-Location bot
python main.py
