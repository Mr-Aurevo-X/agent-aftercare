# Dependency-free tests: powershell -NoProfile -ExecutionPolicy Bypass -File tests\Run-Tests.ps1
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\skills\blame\scripts\Blame-Core.ps1')
$script:failed = 0; $script:passed = 0
function Test-Case([string]$Name, [scriptblock]$Body) {
    try { & $Body; $script:passed++; "ok    $Name" }
    catch { $script:failed++; "FAIL  $Name :: $($_.Exception.Message)" }
}
function Assert-Equal($Expected, $Actual) { if ($Expected -ne $Actual) { throw "expected <$Expected>, got <$Actual>" } }

$t0 = [datetime]'2026-01-01'
$onset = $t0.AddDays(20)
function P($Time, $Type = 'app-crash', $Name = 'SonsOfTheForest.exe', $Module = '') { New-BlameProblem -Time $Time -Type $Type -Name $Name -Module $Module }
function C($Time, $Type, $Name, [switch]$DayOnly) { New-BlameChange -Time $Time -Type $Type -Name $Name -DayOnly:$DayOnly }
function Investigate($Problems, $Changes) { @(Get-BlameReport -Problems @($Problems) -Changes @($Changes) -Coverage @{ 'app-crash' = $t0; 'bluescreen' = $t0; 'disk-error' = $t0 }) }

Test-Case 'related app update just before repeated crashes is a strong lead' {
    $r = Investigate @((P $onset), (P $onset.AddDays(1))) @((C $onset.AddHours(-5) 'app' 'Sons Of The Forest'))
    Assert-Equal 'known' $r[0].Start; Assert-Equal 2 $r[0].Count; Assert-Equal 'strong' $r[0].Leads[0].Confidence }
Test-Case 'a single crash is never a strong lead' {
    $r = Investigate (P $onset) (C $onset.AddHours(-5) 'app' 'Sons Of The Forest')
    Assert-Equal 'possible' $r[0].Leads[0].Confidence }
Test-Case 'unrelated app is hidden' {
    $r = Investigate @((P $onset), (P $onset.AddDays(1))) (C $onset.AddHours(-5) 'app' 'VLC media player')
    Assert-Equal 0 @($r[0].Leads).Count }
Test-Case 'change after the start or older than 72 h is not a lead' {
    $r = Investigate (P $onset) @((C $onset.AddHours(1) 'driver' 'NVIDIA'), (C $onset.AddHours(-73) 'driver' 'NVIDIA'))
    Assert-Equal 0 @($r[0].Leads).Count }
Test-Case 'problem already there when the log begins has an unknown start and no lead' {
    $r = Investigate @((P $t0.AddDays(1)), (P $onset)) (C $t0.AddHours(20) 'app' 'Sons Of The Forest')
    Assert-Equal 'unknown' $r[0].Start; Assert-Equal 0 @($r[0].Leads).Count }
Test-Case 'change repeating on 3 days is routine' {
    $c = @(1, 2, 3 | ForEach-Object { C $onset.AddDays(-$_).AddHours(1) 'driver' 'WireGuard' })
    Assert-Equal 0 @((Investigate (P $onset 'bluescreen' '0x1a') $c)[0].Leads).Count }
Test-Case 'driver before a bluescreen is possible' {
    $r = Investigate (P $onset 'bluescreen' '0x1a') (C $onset.AddHours(-3) 'driver' 'Realtek')
    Assert-Equal 'possible' $r[0].Leads[0].Confidence }
Test-Case 'crash inside an NVIDIA module links to the NVIDIA driver' {
    $r = Investigate @((P $onset 'app-crash' 'game.exe' 'nvwgf2umx.dll'), (P $onset.AddDays(1) 'app-crash' 'game.exe' 'nvwgf2umx.dll')) (C $onset.AddHours(-3) 'driver' 'NVIDIA oem12.inf')
    Assert-Equal 'strong' $r[0].Leads[0].Confidence }
Test-Case 'disk errors never blame software and sort first' {
    $r = Investigate @((P $onset), (P $onset 'disk-error' 'disk 5')) (C $onset.AddHours(-3) 'driver' 'NVIDIA')
    Assert-Equal 'disk-error' $r[0].Type; Assert-Equal 0 @($r[0].Leads).Count; Assert-Equal $true $r[0].DataAtRisk }
Test-Case 'date-only install on the day of the crash counts' {
    $r = Investigate @((P $onset.AddHours(9)), (P $onset.AddDays(1))) (C $onset 'app' 'Sons Of The Forest' -DayOnly)
    Assert-Equal 'strong' $r[0].Leads[0].Confidence; Assert-Equal $true $r[0].Leads[0].DayOnly }
Test-Case 'same app from two sources the same day is one change with the exact time' {
    $m = @(Merge-BlameChanges @((C $onset 'app' 'GameInput' -DayOnly), (C $onset.AddHours(4) 'app' 'GameInput')))
    Assert-Equal 1 $m.Count; Assert-Equal $false $m[0].DayOnly }
Test-Case 'Defender updates with changing versions share one key, distinct KBs do not' {
    Assert-Equal (C $t0 'windows-update' 'Defender KB2267602 (Version 1.2.3)').Key (C $t0 'windows-update' 'Defender KB2267602 (Version 1.2.9)').Key
    Assert-Equal $false ((C $t0 'windows-update' 'Cumulative KB1').Key -eq (C $t0 'windows-update' 'Cumulative KB2').Key) }
Test-Case 'names differing only by a number stay distinct for apps' {
    Assert-Equal $false ((C $t0 'app' 'Portal').Key -eq (C $t0 'app' 'Portal 2').Key) }
Test-Case 'short names do not match by accident' {
    $r = Investigate @((P $onset 'app-crash' 'obs.exe'), (P $onset.AddDays(1) 'app-crash' 'obs.exe')) (C $onset.AddHours(-3) 'app' 'Jobs Observer')
    Assert-Equal 0 @($r[0].Leads).Count }
Test-Case 'Store apps delivered by Windows Update are not system changes, definitions are ignored' {
    Assert-Equal 'store-app' (New-BlameUpdate $t0 '9NBLGGH4LS1F-Microsoft.StorePurchaseApp').Type
    Assert-Equal 'windows-update' (New-BlameUpdate $t0 '2026-12 Security (KB5143579)').Type
    Assert-Equal $true ($null -eq (New-BlameUpdate $t0 'Defender KB2267602 (Version 1.2)')) }
Test-Case 'one app crash after a system update shows no lead, repeated ones do' {
    $c = C $onset.AddHours(-3) 'windows-update' 'KB123'
    Assert-Equal 0 @((Investigate (P $onset) $c)[0].Leads).Count
    Assert-Equal 1 @((Investigate @((P $onset), (P $onset.AddDays(1))) $c)[0].Leads).Count }
Test-Case 'a crash reports its main module and drive, never the full path' {
    $r = Investigate @((New-BlameProblem $onset 'app-crash' 'a.exe' 'x.dll' 'd:\Users\someone\a.exe'), (New-BlameProblem $onset.AddDays(1) 'app-crash' 'a.exe' 'x.dll' 'd:\Users\someone\a.exe'))
    Assert-Equal 'x.dll' $r[0].Module; Assert-Equal 'D:' $r[0].Drive
    Assert-Equal $false (($r | ConvertTo-Json -Depth 5) -like '*someone*') }
Test-Case 'nothing recorded gives an empty report' { Assert-Equal 0 @(Investigate @() @()).Count }
Test-Case 'user date covers that whole day' {
    Assert-Equal '2026-01-06 00:00' (ConvertTo-BlameOnset '2026-01-05').ToString('yyyy-MM-dd HH:mm')
    Assert-Equal '2026-01-05 14:30' (ConvertTo-BlameOnset '2026-01-05 14:30').ToString('yyyy-MM-dd HH:mm') }
Test-Case 'ambiguous date is refused' {
    $refused = $false; try { $null = ConvertTo-BlameOnset '05/01/2026' } catch { $refused = $true }; Assert-Equal $true $refused }
Test-Case 'recent changes: drivers before apps, routine left out' {
    $c = @((C $onset.AddHours(-2) 'app' 'VLC'), (C $onset.AddHours(-9) 'driver' 'NVIDIA'))
    $c += 1, 2, 3 | ForEach-Object { C $onset.AddDays(-$_).AddHours(1) 'service' 'Daily' }
    $r = @(Get-BlameRecentChanges -Changes $c -Onset $onset)
    Assert-Equal 2 $r.Count; Assert-Equal 'NVIDIA' $r[0].Name }

"$($script:passed) passed, $($script:failed) failed"
if ($script:failed) { exit 1 }
