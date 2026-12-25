<#
.SYNOPSIS
  Idempotently push branches/tags (v6.3.1 -> v8.0.0) and publish GitHub Releases with images & demo video.
.DESCRIPTION
  Run after signing in once with:
    $env:HTTPS_PROXY = "http://127.0.0.1:7897"
    gh auth login
  Never force-pushes. Safe to re-run (updates existing release notes/assets).
#>

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

if (-not $env:HTTPS_PROXY) {
  $proxyCheck = Test-NetConnection -ComputerName 127.0.0.1 -Port 7897 -InformationLevel Quiet -WarningAction SilentlyContinue
  if ($proxyCheck) {
    $env:HTTPS_PROXY = "http://127.0.0.1:7897"
    $env:HTTP_PROXY = "http://127.0.0.1:7897"
    Write-Host "[Proxy] Using http://127.0.0.1:7897" -ForegroundColor Cyan
  }
}

Write-Host "[Auth] Checking GitHub CLI login..." -ForegroundColor Cyan
gh auth status
if ($LASTEXITCODE -ne 0) {
  Write-Host "`n请先登录 GitHub CLI：" -ForegroundColor Yellow
  Write-Host '  $env:HTTPS_PROXY="http://127.0.0.1:7897"; gh auth login' -ForegroundColor White
  Write-Host "登录后重新运行: .\scripts\publish_github_releases.ps1" -ForegroundColor Yellow
  exit 1
}

Write-Host "[Git] Pushing main, feat/gui-agent-v7, and all tags (no force)..." -ForegroundColor Cyan
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
git push origin main
git push origin feat/gui-agent-v7
git push origin --tags
$ErrorActionPreference = $prevEap

$Releases = @(
  @{
    Tag = "v6.3.1"
    Title = "v6.3.1 — Desktop & Edge Browser Direct Control / 桌面与浏览器直控版"
    Notes = "docs/releases/v6.3.1.md"
    Assets = @("docs/assets/releases/v6.3.1_desktop_browser.png")
    Latest = $false
  },
  @{
    Tag = "v7.0.0"
    Title = "v7.0.0 — Five-Layer Desktop GUI Agent / 五层桌面 GUI Agent 架构"
    Notes = "docs/releases/v7.0.0.md"
    Assets = @("docs/assets/releases/v7.0.0_five_layer_arch.png")
    Latest = $false
  },
  @{
    Tag = "v7.5.0"
    Title = "v7.5.0 — Live Hardening & Overlay Coexistence / 真机硬化与灵动岛共存版"
    Notes = "docs/releases/v7.5.0.md"
    Assets = @("docs/assets/releases/v7.5.0_coexist_hardening.png")
    Latest = $false
  },
  @{
    Tag = "v7.7.0"
    Title = "v7.7.0 — Asset-Driven 6-State Nebula Orb / 资产驱动六态悬浮球版"
    Notes = "docs/releases/v7.7.0.md"
    Assets = @(
      "docs/assets/releases/v7.7.0_orb_6states.png",
      "docs/assets/releases/v7.7.0_orb_demo.gif"
    )
    Latest = $false
  },
  @{
    Tag = "v7.8.0"
    Title = "v7.8.0 — Full Dashboard & <20ms Interrupt / 主控台回归与瞬时打断版"
    Notes = "docs/releases/v7.8.0.md"
    Assets = @("docs/assets/releases/v7.8.0_dashboard_interrupt.png")
    Latest = $false
  },
  @{
    Tag = "v7.9.0"
    Title = "v7.9.0 — Native Douyin Search & Mutual Exclusion / 抖音原生搜索与互斥防遮挡版"
    Notes = "docs/releases/v7.9.0.md"
    Assets = @("docs/assets/releases/v7.9.0_douyin_live.png")
    Latest = $false
  },
  @{
    Tag = "v8.0.0"
    Title = "v8.0.0 — QQNT Visual Chat & Full Verified Release / 最新正式版（含图片与演示视频）"
    Notes = "docs/releases/v8.0.0.md"
    Assets = @(
      "docs/assets/releases/v8.0.0_demo.mp4",
      "docs/assets/releases/v8.0.0_hero_showcase.png",
      "docs/assets/releases/v7.7.0_orb_demo.gif",
      "docs/assets/releases/v7.9.0_douyin_live.png",
      "docs/assets/releases/v8.0.0_qqnt_live.png"
    )
    Latest = $true
  }
)

foreach ($r in $Releases) {
  Write-Host "`n[Release] Publishing $($r.Tag)..." -ForegroundColor Green
  $prevEap = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  $null = & gh release view $r.Tag 2>&1
  $existsCode = $LASTEXITCODE
  $ErrorActionPreference = $prevEap
  if ($existsCode -eq 0) {
    gh release edit $r.Tag --title $r.Title --notes-file $r.Notes
    if ($r.Assets.Count -gt 0) {
      gh release upload $r.Tag @($r.Assets) --clobber
    }
    if ($r.Latest) {
      gh release edit $r.Tag --latest
    }
  } else {
    $argsList = @("release", "create", $r.Tag, "--title", $r.Title, "--notes-file", $r.Notes)
    if ($r.Latest) {
      $argsList += "--latest"
    }
    $argsList += $r.Assets
    & gh @argsList
    if ($LASTEXITCODE -ne 0) {
      throw "Failed to create release $($r.Tag) (exit code $LASTEXITCODE)"
    }
  }
}

Write-Host "`n✅ 全部版本（v6.3.1 -> v8.0.0）已成功发布到 GitHub！" -ForegroundColor Green
gh release list --limit 25
