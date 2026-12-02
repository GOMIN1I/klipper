# Клиппер для Windows: первый запуск. Ставит Python (если нет), ffmpeg и библиотеки, создаёт ярлыки.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
# Кириллица в имени пользователя (C:\Users\Артём): Python должен печатать пути в UTF-8, а консоль читать их так же.
$env:PYTHONUTF8 = "1"; $env:PYTHONIOENCODING = "utf-8"
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$App = Split-Path -Parent $MyInvocation.MyCommand.Path
$Data = Join-Path $env:APPDATA "Klipper"
$Venv = Join-Path $Data "venv"
New-Item -ItemType Directory -Force -Path $Data | Out-Null
$Log = Join-Path $Data "setup-log.txt"
# %TEMP% бывает коротким именем 8.3 (C:\Users\12C2~1) и не открывается при кириллице в профиле: свои временные файлы держим в папке данных.
$Tmp = Join-Path $Data "tmp"
New-Item -ItemType Directory -Force -Path $Tmp | Out-Null
$env:TEMP = $Tmp; $env:TMP = $Tmp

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
    $inst = Join-Path $Tmp "python-3.12.8-amd64.exe"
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

# Скачивание с докачкой и повторами: curl.exe есть в Windows 10/11, иначе Invoke-WebRequest.
function Get-File($url, $out) {
    $curl = Join-Path $env:SystemRoot "System32\curl.exe"
    if (Test-Path $curl) {
        # -sS: без прогресс-бара (он идёт в stderr, а при ErrorActionPreference=Stop PowerShell принимает его за ошибку), но с текстом ошибки.
        $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        $msg = & $curl -L --fail --retry 5 --retry-delay 3 --retry-all-errors -C - --connect-timeout 20 -sS -o $out $url 2>&1 | Out-String
        $code = $LASTEXITCODE
        $ErrorActionPreference = $prev
        if ($code -ne 0) { throw "curl код $code $($msg.Trim())" }
    } else {
        Invoke-WebRequest $url -OutFile $out -UseBasicParsing
    }
}

function Install-FfZip($zip) {
    $tmp = Join-Path $Tmp "ffmpeg-klipper"
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $bin = Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1
    if (-not $bin) { throw "в архиве нет ffmpeg.exe" }
    $root = $bin.Directory.Parent.FullName
    if (Test-Path $FfDir) { Remove-Item -Recurse -Force $FfDir }
    New-Item -ItemType Directory -Force -Path (Split-Path $FfDir) | Out-Null
    Move-Item $root $FfDir
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

if (-not $HaveFf -and -not (Test-Path $FfExe)) {
    Say "Ставлю ffmpeg (около 100-150 МБ)"
    $zip = Join-Path $Tmp "ffmpeg-klipper.zip"
    $manual = Join-Path $App "ffmpeg.zip"
    $done = $false
    if (Test-Path $manual) {
        try { Install-FfZip $manual; $done = $true } catch { Write-Host "ffmpeg.zip рядом с программой не подошёл: $_" -ForegroundColor Yellow }
    }
    $urls = @(
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
        "https://ghfast.top/https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip"
    )
    $errs = @()
    foreach ($u in $urls) {
        if ($done) { break }
        try {
            Write-Host "Источник: $u"
            if (Test-Path $zip) { Remove-Item -Force $zip }
            Get-File $u $zip
            Install-FfZip $zip
            Remove-Item -Force $zip -ErrorAction SilentlyContinue
            $done = $true
        } catch {
            $errs += "$u -> $_"
            Write-Host "Не вышло, пробую другой источник..." -ForegroundColor Yellow
        }
    }
    if (-not $done) {
        $errs | Out-File -Append -Encoding utf8 $Log
        Write-Host ""
        Write-Host ($errs -join "`n") -ForegroundColor DarkGray
        Fail ("не получилось скачать ffmpeg ни с одного источника (причины выше). Что можно сделать: " +
              "1) отключить VPN/прокси или включить его, если сайт недоступен; " +
              "2) скачать ffmpeg-release-essentials.zip с gyan.dev/ffmpeg/builds, переименовать в ffmpeg.zip, положить в папку " + $App + " и запустить Клиппер снова.")
    }
}

# --- 3. Окружение и библиотеки ---------------------------------------------------------------------
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    Say "Создаю окружение программы"
    $ErrorActionPreference = "Continue"
    & $Py -m venv $Venv *>> $Log
    $ErrorActionPreference = "Stop"
    if ($LASTEXITCODE -ne 0) { Fail "не получилось создать окружение Python" }
}
$VPy = Join-Path $Venv "Scripts\python.exe"
Say "Скачиваю библиотеки и нейросеть для речи (это самое долгое)"
$ErrorActionPreference = "Continue"   # pip пишет предупреждения в stderr, это не ошибка
& $VPy -m pip install --upgrade pip *>> $Log
& $VPy -m pip install -r (Join-Path $App "requirements-windows.txt") *>> $Log
$ErrorActionPreference = "Stop"
if ($LASTEXITCODE -ne 0) { Write-Host (Get-Content $Log -Tail 15 | Out-String) -ForegroundColor DarkGray; Fail "не получилось скачать библиотеки (последние строки журнала выше). Проверь интернет/VPN и запусти Клиппер снова." }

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
