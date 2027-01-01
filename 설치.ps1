# 키트 설치 — 한 번에: git·파이썬 확인(없으면 설치) → .venv → 필요한 것 설치 → 자체 시험 → 쿨메신저 도구 확인
# 실행: 키트 폴더에서  powershell -ExecutionPolicy Bypass -File .\설치.ps1
$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}   # 파이썬(-X utf8) 출력의 한글이 깨지지 않게
function Step($m) { Write-Host "`n▶ $m" -ForegroundColor Cyan }
function Have($c) { [bool](Get-Command $c -ErrorAction SilentlyContinue) }

Step "1/6 git 확인"
if (-not (Have git)) {
  if (Have winget) { winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements }
  else { Write-Host "git 이 없고 winget 도 없습니다. https://git-scm.com/download/win 에서 설치한 뒤 이 창을 닫고 다시 실행하세요." -ForegroundColor Yellow }
} else { git --version }

Step "2/6 파이썬 확인 (3.11 이상)"
# py 런처는 쓰지 않는다 (새 런처가 «설치할까요?» 를 물으며 멈출 수 있다). python.exe 를 직접 찾는다.
function Find-Python {
  $cands = @()
  $cands += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object { $_.FullName }
  $cands += Get-ChildItem "C:\Program Files\Python3*\python.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | ForEach-Object { $_.FullName }
  $cands += (Get-Command python -All -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch "WindowsApps" } | ForEach-Object { $_.Source })
  foreach ($c in $cands) {
    $v = & $c -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
    if ($v -and [int]$v -ge 311) { return $c }
  }
}
$py = Find-Python
if (-not $py -and (Have winget)) {
  winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
  $py = Find-Python
}
if (-not $py) {
  Write-Host "파이썬 3.11 이상을 찾지 못했습니다. 이 창을 닫고 새 창에서 설치.ps1 을 한 번 더 실행해 보세요. 그래도 안 되면 https://www.python.org/downloads/ 에서 설치(Add to PATH 체크) 후 다시 실행하세요." -ForegroundColor Yellow
  exit 1
}
Write-Host "사용할 파이썬: $py"

Step "3/6 .venv 만들기"
if (-not (Test-Path ".venv\Scripts\python.exe")) {
  & $py -m venv .venv
}
$vp = ".\.venv\Scripts\python.exe"

Step "4/6 필요한 것 설치 (몇 분 걸립니다)"
& $vp -m pip install --upgrade pip -q
& $vp -m pip install -r requirements.txt -q
$pipOk = ($LASTEXITCODE -eq 0)
if (Test-Path "쿨메신저\requirements.txt") { & $vp -m pip install -r "쿨메신저\requirements.txt" -q; if ($LASTEXITCODE -ne 0) { $pipOk = $false } }

Step "5/6 자체 시험 3개"
$ok = $pipOk
& $vp -X utf8 order_verify.py --selftest; if ($LASTEXITCODE -ne 0) { $ok = $false }
& $vp -X utf8 order_guard.py --selftest | Select-Object -Last 1; if ($LASTEXITCODE -ne 0) { $ok = $false }
& $vp -X utf8 order_testpdf.py selftest | Select-Object -Last 1; if ($LASTEXITCODE -ne 0) { $ok = $false }

Step "구글 열쇠 없이 로그인할 때 쓰는 Node.js 확인"
if (-not (Have node.exe) -and -not (Test-Path "$env:ProgramFiles\nodejs\node.exe")) {
  if (Have winget) { winget install --id OpenJS.NodeJS.LTS -e --accept-package-agreements --accept-source-agreements }
  if (-not (Have winget) -or $LASTEXITCODE -ne 0) {
    Write-Warning "Node.js LTS는 https://nodejs.org/ 에서 직접 설치할 수 있습니다. 키트 설치는 계속합니다."
  }
}

Step "6/6 쿨메신저 도구 확인"
& $vp -c "import win32ui" 2>$null
if ($LASTEXITCODE -ne 0 -and (Have winget)) {   # 새 컴퓨터에는 마이크로소프트 실행 부품(64비트)이 없을 때가 있다
  Write-Host "마이크로소프트 실행 부품(Visual C++)을 설치합니다. 허용을 묻는 창이 뜨면 [예] 를 눌러 주세요."
  winget install --id Microsoft.VCRedist.2015+.x64 -e --accept-package-agreements --accept-source-agreements
}
& $vp -X utf8 -c "import sys; sys.path.insert(0,'쿨메신저'); import coolmessenger_mcp; print('쿨메신저 도구 불러오기 OK')"
if ($LASTEXITCODE -ne 0) { $ok = $false }

# 덤: 크롬 확인(없으면 설치) · 안티그래비티 도구 등록 · 바탕화면 «품의결제» 아이콘 — 실패해도 설치는 계속
Step "마무리 (크롬 · 도구 등록 · 바탕화면 아이콘)"
$chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ }
if (-not $chrome) {
  if (Have winget) { winget install --id Google.Chrome -e --accept-package-agreements --accept-source-agreements }
  else { Write-Host "크롬이 없습니다. https://www.google.com/chrome/ 에서 설치해 주세요." -ForegroundColor Yellow }
} else { Write-Host "크롬 있음" }
if (-not (@("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ })) {
  $ok = $false; Write-Host "크롬이 아직 없습니다. https://www.google.com/chrome/ 에서 설치해 주세요." -ForegroundColor Yellow
}
& $vp -X utf8 mcp_등록.py
try {
  $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) "품의결제.lnk"))
  $lnk.TargetPath = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
  $lnk.Arguments = "-X utf8 order_widget.py"
  $lnk.WorkingDirectory = $PSScriptRoot
  $lnk.Save()
  Write-Host "바탕화면에 «품의결제» 아이콘을 만들었습니다"
} catch { Write-Host "바탕화면 아이콘은 만들지 못했습니다 — 키트 폴더의 위젯_열기.bat 을 쓰시면 됩니다" }

if ($ok) { Write-Host "`n✅ 설치 끝 — 자체 시험과 도구 확인이 모두 통과했습니다." -ForegroundColor Green }
else { Write-Host "`n⚠️ 위에서 실패한 줄이 있습니다. 잘못하신 게 아닙니다 — 그 화면을 AI 에게 그대로 보여 주세요." -ForegroundColor Yellow; exit 1 }
