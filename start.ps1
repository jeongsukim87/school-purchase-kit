# PowerShell 5.1 · irm .../start.ps1 | iex
& {
    $ErrorActionPreference = 'Stop'
    $repo = 'https://github.com/jeongsukim87/school-purchase-kit'
    $base = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) '품의결제'
    $kit = Join-Path $base '키트'
    [void][IO.Directory]::CreateDirectory($base)
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (!$winget) {
        Write-Warning 'winget이 없습니다. 앱 설치 관리자를 직접 받으세요. https://aka.ms/getwinget'
    }
    function Find-KitGit {
        $cmd = Get-Command git.exe -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
        $path = 'C:\Program Files\Git\cmd\git.exe'
        if (Test-Path -LiteralPath $path) { return $path }
    }
    $git = Find-KitGit
    if (!$git -and $winget) {
        try { winget install --id Git.Git -e --accept-package-agreements --accept-source-agreements }
        catch { Write-Warning 'Git을 설치하지 못했습니다.' }
        $git = Find-KitGit
    }
    if ($git) { $env:Path = (Split-Path $git) + ';' + $env:Path }
    if (Test-Path -LiteralPath $kit) {
        if ($git -and (Test-Path -LiteralPath (Join-Path $kit '.git'))) {
            try { & $git -C $kit pull --ff-only; $updated = ($LASTEXITCODE -eq 0) }
            catch { $updated = $false }
            if (!$updated) { Write-Warning '업데이트하지 못했습니다. 기존 키트를 그대로 씁니다.' }
        } else {
            Write-Warning '기존 키트를 덮어쓰지 않고 그대로 씁니다.'
        }
    } else {
        $stage = Join-Path $base ([guid]::NewGuid().ToString())
        [void][IO.Directory]::CreateDirectory($stage)
        $source = Join-Path $stage 'kit'
        $cloned = $false
        if ($git) {
            try { & $git clone "$repo.git" $source; $cloned = ($LASTEXITCODE -eq 0) }
            catch { $cloned = $false }
        }
        if (!$cloned) {
            Write-Host 'Git 대신 main.zip으로 받습니다.'
            $zip = Join-Path $stage 'main.zip'
            Invoke-WebRequest "$repo/archive/refs/heads/main.zip" -UseBasicParsing -OutFile $zip
            Expand-Archive -LiteralPath $zip -DestinationPath $stage
            $source = Join-Path $stage 'school-purchase-kit-main'
        }
        [IO.Directory]::Move($source, $kit)
        if ((Split-Path $stage) -eq $base) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
    # 설치 스크립트가 종료돼도 원래 PowerShell 창은 유지한다.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $kit '설치.ps1')
    # 설치가 덜 됐어도 AI 앱은 연다. AI가 1-2에서 남은 설치를 이어서 한다.
    if ($LASTEXITCODE) { Write-Warning '잘못하신 게 아닙니다. 덜 끝난 설치는 1-2에서 AI가 이어서 합니다.' }

    function Find-KitApp($relative) {
        foreach ($dir in @("$env:LOCALAPPDATA\Programs", $env:LOCALAPPDATA, $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
            if ($dir -and (Test-Path -LiteralPath "$dir\$relative")) { return "$dir\$relative" }
        }
    }
    $app = Find-KitApp 'Antigravity\Antigravity.exe'
    if (!$app -and $winget) {
        try { winget install --id Google.Antigravity -e --accept-package-agreements --accept-source-agreements }
        catch { Write-Warning '안티그래비티 자동 설치를 마치지 못했습니다.' }
        $app = Find-KitApp 'Antigravity\Antigravity.exe'
    }
    if ($app) { Start-Process -FilePath $app }
    else { Write-Warning '안티그래비티를 직접 설치하고 열어 주세요. https://antigravity.google/download' }
    Write-Host '1. 안티그래비티에서 구글로 로그인하세요.'
    Write-Host '2. [폴더 열기]에서 바탕화면 → 품의결제 → 키트를 여세요.'
    Write-Host '3. 연수자료 1-2를 복사해 안티그래비티에 붙여넣으세요.'
    $chrome = Find-KitApp 'Google\Chrome\Application\chrome.exe'
    if ($chrome) { Start-Process -FilePath $chrome -ArgumentList ('"' + (Join-Path $kit '안내\연수자료.html') + '"') }
    else { Write-Warning '크롬을 설치하고 키트의 안내 폴더에서 연수자료.html을 여세요.' }
}
