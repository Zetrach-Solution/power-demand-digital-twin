<#
Registers one self-hosted runner with the label `deploy`, meant for the staging deploy (the `deploy` job of .github/workflows/build_images.yml; 2026-11-22).
The host is CPU-bound, so this adds no test capacity: it keeps a staging deploy from queueing behind unit tests.

Run by the Operator, elevated (it installs a Windows service). Needs one short-lived registration token from the project lead, in
$env:PGDT_STATE_DIR\secrets\runner_registration_token.txt (or the file named by $env:PGDT_RUNNER_TOKEN_FILE). The script reads it without
printing it and deletes the file after use. With neither variable set it stops before it changes anything.

    powershell -ExecutionPolicy Bypass -File orchestration/register_deploy_runner.ps1

Reuses the runner package already on this host (no download). Safe to run again: an existing deploy runner is left alone.
#>
$ErrorActionPreference = "Stop"
$repoUrl = "https://github.com/Zetrach-Solution/power-demand-digital-twin"
$package = Get-ChildItem "C:\actions-runner-pgdt-ai\actions-runner-win-x64-*.zip" | Select-Object -First 1
$target  = "C:\actions-runner-pgdt-deploy"
$tokenFile = $env:PGDT_RUNNER_TOKEN_FILE
if (-not $tokenFile) {
    if (-not $env:PGDT_STATE_DIR) { throw "neither PGDT_RUNNER_TOKEN_FILE nor PGDT_STATE_DIR is set: name the registration token file" }
    $tokenFile = Join-Path $env:PGDT_STATE_DIR "secrets\runner_registration_token.txt"
}

if (Test-Path "$target\.runner") { Write-Host "deploy runner already configured at $target"; exit 0 }
if (-not $package)               { throw "no runner package under C:\actions-runner-pgdt-ai" }
if (-not (Test-Path $tokenFile)) { throw "no registration token file: ask the project lead through the Lead session" }

New-Item -ItemType Directory -Force $target | Out-Null
Expand-Archive -Path $package.FullName -DestinationPath $target -Force
$token = (Get-Content $tokenFile -Raw).Trim()
try {
    & "$target\config.cmd" --unattended --url $repoUrl --token $token --name "pgdt-deploy" --labels "deploy" --work "_work" --runasservice --replace | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "config.cmd failed with exit code $LASTEXITCODE" }
} finally {
    $token = $null
    Remove-Item $tokenFile -Force -ErrorAction SilentlyContinue
}
Write-Host "registered runner pgdt-deploy (label: deploy) as a service"
