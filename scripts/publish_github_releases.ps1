<#
.SYNOPSIS
  Idempotently push branches/tags (v1.0.0 -> v8.5.0) and publish/update all 24 GitHub Releases with showcase images & assets.
.DESCRIPTION
  Run after signing in once with:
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
  Write-Host '  gh auth login' -ForegroundColor White
  Write-Host "登录后重新运行: .\scripts\publish_github_releases.ps1" -ForegroundColor Yellow
  exit 1
}

Write-Host "[Git] Pushing main, duplex/merged, and all tags (no force)..." -ForegroundColor Cyan
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
git push origin main
git push origin duplex/merged
git push origin --tags
$ErrorActionPreference = $prevEap

$Releases = @(
  @{
    Tag = "v1.0.0"
    Title = "v1.0.0 — Original Prototype / 最初版 PyQt5 语音助手"
    Notes = "docs/releases/v1.0.0.md"
    Assets = @("docs/assets/releases/v1.0.0_prototype.png")
    Latest = $false
  },
  @{
    Tag = "v2.0.0"
    Title = "v2.0.0 — Cyan HUD Terminal / 青色科幻 HUD 终端原型"
    Notes = "docs/releases/v2.0.0.md"
    Assets = @("docs/assets/releases/v2.0.0_cyan_hud.png")
    Latest = $false
  },
  @{
    Tag = "v3.0.0"
    Title = "v3.0.0 — Foundation / 模块化异步架构重构"
    Notes = "docs/releases/v3.0.0.md"
    Assets = @("docs/assets/releases/v3.0.0_async_foundation.png")
    Latest = $false
  },
  @{
    Tag = "v4.0.0"
    Title = "v4.0.0 — Mark LXXXV / PyQt6 斯塔克驾驶舱 & Keenable 全栈"
    Notes = "docs/releases/v4.0.0.md"
    Assets = @("docs/assets/releases/v4.0.0_mark_lxxxv.png")
    Latest = $false
  },
  @{
    Tag = "v5.0.0"
    Title = "v5.0.0 — Mark XCIX / WebGL2 体积光 HUD & Brain UI"
    Notes = "docs/releases/v5.0.0.md"
    Assets = @("docs/assets/releases/v5.0.0_webgl2_cockpit.png")
    Latest = $false
  },
  @{
    Tag = "v5.1.0"
    Title = "v5.1.0 — Full-Duplex Voice / 全双工打断续说 & 智能工具门控"
    Notes = "docs/releases/v5.1.0.md"
    Assets = @("docs/assets/releases/v5.1.0_full_duplex_gating.png")
    Latest = $false
  },
  @{
    Tag = "v5.2.0"
    Title = "v5.2.0 — Local Neural TTS / 本地神经语音 & ACES 球体修复"
    Notes = "docs/releases/v5.2.0.md"
    Assets = @("docs/assets/releases/v5.2.0_local_neural_tts.png")
    Latest = $false
  },
  @{
    Tag = "v5.3.0"
    Title = "v5.3.0 — 22 kHz Studio Matcha-Vocos TTS & 90ms Barge-In"
    Notes = "docs/releases/v5.3.0.md"
    Assets = @("docs/assets/releases/v5.3.0_studio_22khz_tts.png")
    Latest = $false
  },
  @{
    Tag = "v5.4.0"
    Title = "v5.4.0 — Silero VAD, WeSpeaker Voiceprint Lock & Keenable Pro"
    Notes = "docs/releases/v5.4.0.md"
    Assets = @("docs/assets/releases/v5.4.0_silero_voiceprint.png")
    Latest = $false
  },
  @{
    Tag = "v5.5.0"
    Title = "v5.5.0 — Spacebar Push-to-Talk / 物理空格键双模式"
    Notes = "docs/releases/v5.5.0.md"
    Assets = @("docs/assets/releases/v5.5.0_spacebar_ptt.png")
    Latest = $false
  },
  @{
    Tag = "v5.6.0"
    Title = "v5.6.0 — Bilingual Flagship Release / 双语旗舰主页与展示图"
    Notes = "docs/releases/v5.6.0.md"
    Assets = @("docs/assets/releases/v5.6.0_flagship_bilingual.png")
    Latest = $false
  },
  @{
    Tag = "v5.6.1"
    Title = "v5.6.1 — 糖果 (Candy) 核心身份 · v1/ 归档 · 非商业且禁止参赛协议"
    Notes = "docs/releases/v5.6.1.md"
    Assets = @("docs/assets/releases/v5.6.1_candy_identity.png")
    Latest = $false
  },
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
    Title = "v8.0.0 — QQNT Visual Chat & Full Verified Release / QQNT 真机全链与演示视频版"
    Notes = "docs/releases/v8.0.0.md"
    Assets = @(
      "docs/assets/releases/v8.0.0_demo.mp4",
      "docs/assets/releases/v8.0.0_hero_showcase.png",
      "docs/assets/releases/v7.7.0_orb_demo.gif",
      "docs/assets/releases/v7.9.0_douyin_live.png",
      "docs/assets/releases/v8.0.0_qqnt_live.png"
    )
    Latest = $false
  },
  @{
    Tag = "v8.1.0"
    Title = "v8.1.0 — Full-Duplex Voice & Continuous Vision / 全双工升级与持续看屏（Stages 0–4）"
    Notes = "docs/releases/v8.1.0.md"
    Assets = @("docs/assets/releases/v8.1.0_full_duplex_upgrade.png")
    Latest = $false
  },
  @{
    Tag = "v8.2.0"
    Title = "v8.2.0 — Live Hardening: Douyin Single-Path, QQ Tray & Anti-Self-Interrupt / 真机治理与防自断版"
    Notes = "docs/releases/v8.2.0.md"
    Assets = @("docs/assets/releases/v8.2.0_live_hardening.png")
    Latest = $false
  },
  @{
    Tag = "v8.3.0"
    Title = "v8.3.0 — Hybrid Vector Memory, Local Archive & WebGL2 3D Brain / 向量记忆、档案库与 3D 脑图版"
    Notes = "docs/releases/v8.3.0.md"
    Assets = @("docs/assets/releases/v8.3.0_memory_brain_arch.png")
    Latest = $false
  },
  @{
    Tag = "v8.4.0"
    Title = "v8.4.0 — Dual-Mode 3D Brain (Fiber + Neuron) & Verified Clear / 双模式 3D 大脑与清空闭环版"
    Notes = "docs/releases/v8.4.0.md"
    Assets = @(
      "docs/assets/releases/v8.4.0_dual_brain_showcase.png",
      "docs/assets/releases/v8.4.0_brain_fiber.png",
      "docs/assets/releases/v8.4.0_brain_neuron.png"
    )
    Latest = $false
  },
  @{
    Tag = "v8.5.0"
    Title = "v8.5.0 — Flicker-Free Orb, Deduplicated Memory & Auto-Growing 3D Brain / 最新正式版"
    Notes = "docs/releases/v8.5.0.md"
    Assets = @(
      "docs/assets/releases/v8.5.0_hero_showcase.png",
      "docs/assets/releases/v8.5.0_orb_tactical.png",
      "docs/assets/releases/v8.5.0_neuron_12.png",
      "docs/assets/releases/v8.5.0_neuron_60.png",
      "docs/assets/releases/v8.5.0_neuron_150.png",
      "docs/assets/releases/v8.5.0_fiber_150.png"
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

Write-Host "`n✅ 全部 24 个版本（v1.0.0 -> v8.5.0）已配图成功发布到 GitHub！" -ForegroundColor Green
gh release list --limit 30
