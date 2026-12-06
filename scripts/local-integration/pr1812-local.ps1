param(
  [ValidateSet('start','stop','status','build','configure','seed')][string]$Action = 'status',
  [string]$AssetsRoot = (Join-Path $env:USERPROFILE 'OneDrive - Microsoft\Documents\ChatGPT\BondDraftAI')
)
$ErrorActionPreference = 'Stop'
$env:BB_LOCAL_INSTANCE = 'pr1812-v102-20261206'
$env:BB_LOCAL_ASSETS_ROOT = (Resolve-Path -LiteralPath $AssetsRoot).Path
Push-Location (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
try {
  $scriptName = switch ($Action) {
    'build' { 'build-linux-worker.mjs' }
    'configure' { 'configure-generation.mjs' }
    default { "$Action.mjs" }
  }
  & node (Join-Path $PSScriptRoot $scriptName)
  if ($LASTEXITCODE -ne 0) { throw "Local test $Action failed ($LASTEXITCODE)" }
} finally { Pop-Location }
