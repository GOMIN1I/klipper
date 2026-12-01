# Клиппер для Windows: первый запуск. Ставит Python (если нет), ffmpeg и библиотеки, создаёт ярлыки.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$App = Split-Path -Parent $MyInvocation.MyCommand.Path
$Data = Join-Path $env:APPDATA "Klipper"
$Venv = Join-Path $Data "venv"
New-Item -ItemType Directory -Force -Path $Data | Out-Null
$Log = Join-Path $Data "setup-log.txt"

function Say($t) { Write-Host ""; Write-Host "==> $t" -ForegroundColor Cyan }
function Fail($t) { Write-Host ""; Write-Host "Ошибка: $t" -ForegroundColor Red; Write-Host "Журнал: $Log"; exit 1 }

Write-Host "Клиппер: подготовка к первому запуску. Это один раз, 5–15 минут (скачается около 600 МБ)." -ForegroundColor Green

# --- 1. Python 3.11+ ------------------------------------------------------------------------------
function Find-Python {
    foreach ($c in @("py -3.12", "py -3.13", "py -3.11", "python")) {
        try {
            $parts = $c.Split(" ")
            $exe = $parts[0]; $pargs = @($parts | Select-Object -Skip 1)
            $v = & $exe @pargs -c "import sys; print('%d.%d' % sys.version_info[:2]); print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $v) {
                $ver = [version]$v[0]
                if ($ver -ge [version]"3.11") { return $v[1] }
            }
        } catch {}
    }
    $local = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
    if (Test-Path $local) { return $local }
    return $null
}

$Py = Find-Python
if (-not $Py) {
    Say "Ставлю Python 3.12"
    $inst = Join-Path $env:TEMP "python-3.12.8-amd64.exe"
    try {
        Invoke-WebRequest "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe" -OutFile $inst
        Start-Process -Wait -FilePath $inst -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0"
    } catch { Fail "не получилось скачать Python. Поставь его сам с python.org (версия 3.12) и запусти Клиппер снова." }
    $Py = Find-Python
    if (-not $Py) { Fail "Python не нашёлся после установки. Перезагрузи компьютер и запусти Клиппер снова." }
}
Write-Host "Python: $Py"

# --- 2. ffmpeg ------------------------------------------------------------------------------------
$FfDir = Join-Path $Data "tools\ffmpeg"
$FfExe = Join-Path $FfDir "bin\ffmpeg.exe"
$HaveFf = (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and (Get-Command ffprobe -ErrorAction SilentlyContinue)
if (-not $HaveFf -and -not (Test-Path $FfExe)) {
    Say "Скачиваю ffmpeg (около 150 МБ)"
    $zip = Join-Path $env:TEMP "ffmpeg-klipper.zip"
    try {
        Invoke-WebRequest "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" -OutFile $zip
        $tmp = Join-Path $env:TEMP "ffmpeg-klipper"
        if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
        Expand-Archive -Path $zip -DestinationPath $tmp -Force
        $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
        if (Test-Path $FfDir) { Remove-Item -Recurse -Force $FfDir }
        New-Item -ItemType Directory -Force -Path (Split-Path $FfDir) | Out-Null
        Move-Item $inner.FullName $FfDir
        Remove-Item -Force $zip; Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    } catch { Fail "не получилось скачать ffmpeg. Проверь интернет и запусти Клиппер снова." }
}

# --- 3. Окружение и библиотеки ---------------------------------------------------------------------
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    Say "Создаю окружение программы"
    & $Py -m venv $Venv *>> $Log
    if ($LASTEXITCODE -ne 0) { Fail "не получилось создать окружение Python" }
}
$VPy = Join-Path $Venv "Scripts\python.exe"
Say "Скачиваю библиотеки и нейросеть для речи (это самое долгое)"
& $VPy -m pip install --upgrade pip *>> $Log
& $VPy -m pip install -r (Join-Path $App "requirements-windows.txt") *>> $Log
if ($LASTEXITCODE -ne 0) { Fail "не получилось скачать библиотеки. Проверь интернет и запусти Клиппер снова." }

# --- 4. Ярлыки ------------------------------------------------------------------------------------
Say "Создаю ярлыки на рабочем столе и в меню Пуск"
$PyW = Join-Path $Venv "Scripts\pythonw.exe"
$Icon = Join-Path $App "ui\icon.ico"
$Shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    try {
        $lnk = $Shell.CreateShortcut((Join-Path $dir "Клиппер.lnk"))
        $lnk.TargetPath = $PyW
        $lnk.Arguments = "-m klipper.app"
        $lnk.WorkingDirectory = $App
        if (Test-Path $Icon) { $lnk.IconLocation = $Icon }
        $lnk.Description = "Клиппер: нарезка видео в вертикальные клипы"
        $lnk.Save()
    } catch {}
}

New-Item -ItemType File -Force -Path (Join-Path $Venv ".ready") | Out-Null
Write-Host ""
Write-Host "Готово! Дальше открывай Клиппер ярлыком на рабочем столе." -ForegroundColor Green
exit 0
