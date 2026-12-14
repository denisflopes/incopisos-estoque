param(
    [switch]$FromDb
)

$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $PSScriptRoot
Set-Location $RepoDir

Write-Host "==> 1/3 Gerando site estatico em dist/..." -ForegroundColor Cyan
if ($FromDb) {
    uv run python scripts/build_static.py --from-db --out dist
} else {
    uv run python scripts/build_static.py --out dist
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "==> 2/3 Preparando branch gh-pages..." -ForegroundColor Cyan
git fetch origin gh-pages
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$TmpDir = Join-Path $RepoDir ".gh-pages-tmp"
if (Test-Path $TmpDir) {
    git worktree remove $TmpDir --force 2>$null
    if (Test-Path $TmpDir) { Remove-Item -Recurse -Force $TmpDir }
}

git worktree add --detach $TmpDir origin/gh-pages
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

try {
    Get-ChildItem -Path $TmpDir -Force | Where-Object { $_.Name -ne ".git" } | Remove-Item -Recurse -Force
    Copy-Item -Path (Join-Path $RepoDir "dist\*") -Destination $TmpDir -Recurse -Force
    Copy-Item -Path (Join-Path $RepoDir "dist\.nojekyll") -Destination $TmpDir -Force

    Write-Host "==> 3/3 Publicando em origin/gh-pages..." -ForegroundColor Cyan
    git -C $TmpDir add -A
    $changes = git -C $TmpDir status --porcelain
    if (-not $changes) {
        Write-Host "Sem alteracoes para publicar em gh-pages." -ForegroundColor Yellow
        exit 0
    }

    $utcNow = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd HH:mm")
    git -C $TmpDir commit -m "Atualização automática de estoque ($utcNow UTC)"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    git -C $TmpDir push origin HEAD:gh-pages
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Write-Host "Publicado com sucesso! https://denisflopes.github.io/incopisos-estoque/" -ForegroundColor Green
} finally {
    git worktree remove $TmpDir --force 2>$null
    if (Test-Path $TmpDir) { Remove-Item -Recurse -Force $TmpDir }
}
