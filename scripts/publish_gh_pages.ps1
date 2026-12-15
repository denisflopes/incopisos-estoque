param(
    [switch]$FromDb
)

$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $PSScriptRoot
Set-Location $RepoDir

$LogDir = Join-Path $RepoDir "data"
if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
$LogFile = Join-Path $LogDir "publish.log"

function Write-Log([string]$msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
    Write-Host $line
}

function Invoke-Native {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [switch]$LogOutput
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevPref
    }
    if ($LogOutput -and $output) {
        $output | ForEach-Object {
            $txt = $_.ToString()
            if ($txt.Trim()) { Add-Content -Path $LogFile -Value $txt -Encoding UTF8 }
        }
    }
    return [PSCustomObject]@{
        ExitCode = $code
        Output   = ($output | ForEach-Object { $_.ToString() }) -join "`n"
    }
}

# Resolve uv.exe reliably even under Task Scheduler minimal PATH
$UvCmd = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
if (-not $UvCmd) {
    $Candidate = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
    if (Test-Path $Candidate) { $UvCmd = $Candidate } else { $UvCmd = "uv" }
}

# Keep log file trimmed to last ~300 lines
if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 200KB)) {
    $tail = Get-Content $LogFile -Tail 200
    Set-Content -Path $LogFile -Value $tail -Encoding UTF8
}

Write-Log "=== Iniciando atualizacao automatica (FromDb=$FromDb) ==="

try {
    Write-Log "1/3 Gerando site estatico em dist/..."
    $buildArgs = if ($FromDb) {
        @("run", "python", "scripts/build_static.py", "--from-db", "--out", "dist")
    } else {
        @("run", "python", "scripts/build_static.py", "--out", "dist")
    }
    $res = Invoke-Native -FilePath $UvCmd -Arguments $buildArgs -LogOutput
    if ($res.ExitCode -ne 0) { throw "Falha no build_static.py (exit $($res.ExitCode)): $($res.Output)" }

    Write-Log "2/3 Preparando branch gh-pages..."
    $res = Invoke-Native -FilePath "git" -Arguments @("fetch", "origin", "gh-pages")
    if ($res.ExitCode -ne 0) { throw "Falha no git fetch origin gh-pages (exit $($res.ExitCode)): $($res.Output)" }

    $TmpDir = Join-Path $RepoDir ".gh-pages-tmp"
    if (Test-Path $TmpDir) {
        Invoke-Native -FilePath "git" -Arguments @("worktree", "remove", $TmpDir, "--force") | Out-Null
        if (Test-Path $TmpDir) { Remove-Item -Recurse -Force $TmpDir }
    }

    $res = Invoke-Native -FilePath "git" -Arguments @("worktree", "add", "--detach", $TmpDir, "origin/gh-pages")
    if ($res.ExitCode -ne 0) { throw "Falha ao criar worktree gh-pages (exit $($res.ExitCode)): $($res.Output)" }

    try {
        Get-ChildItem -Path $TmpDir -Force | Where-Object { $_.Name -ne ".git" } | Remove-Item -Recurse -Force
        Copy-Item -Path (Join-Path $RepoDir "dist\*") -Destination $TmpDir -Recurse -Force
        Copy-Item -Path (Join-Path $RepoDir "dist\.nojekyll") -Destination $TmpDir -Force

        Write-Log "3/3 Publicando em origin/gh-pages..."
        Invoke-Native -FilePath "git" -Arguments @("-C", $TmpDir, "add", "-A") | Out-Null
        $statusRes = Invoke-Native -FilePath "git" -Arguments @("-C", $TmpDir, "status", "--porcelain")
        if (-not $statusRes.Output.Trim()) {
            Write-Log "Sem alteracoes para publicar em gh-pages."
            exit 0
        }

        $utcNow = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm")
        $res = Invoke-Native -FilePath "git" -Arguments @("-C", $TmpDir, "commit", "-m", "Atualização automática de estoque ($utcNow UTC)")
        if ($res.ExitCode -ne 0) { throw "Falha no commit gh-pages (exit $($res.ExitCode)): $($res.Output)" }

        $res = Invoke-Native -FilePath "git" -Arguments @("-C", $TmpDir, "push", "origin", "HEAD:gh-pages") -LogOutput
        if ($res.ExitCode -ne 0) { throw "Falha no push para origin/gh-pages (exit $($res.ExitCode)): $($res.Output)" }

        Write-Log "SUCESSO! Publicado em https://denisflopes.github.io/incopisos-estoque/"
    } finally {
        Invoke-Native -FilePath "git" -Arguments @("worktree", "remove", $TmpDir, "--force") | Out-Null
        if (Test-Path $TmpDir) { Remove-Item -Recurse -Force $TmpDir }
    }
} catch {
    Write-Log "ERRO: $_"
    exit 1
}
