<#
.SYNOPSIS
  What changed on this PC just before it started acting up? Read-only, local, no admin needed.
.PARAMETER Since
  When the trouble BEGAN, not today's date: 'yyyy-MM-dd' or 'yyyy-MM-dd HH:mm'. Lists what changed in the 72 h before.
.PARAMETER Days
  How far back to look (default 30).
.PARAMETER Json
  Machine-readable output.
#>
param([string]$Since, [ValidateRange(4, 365)][int]$Days = 30, [switch]$Json)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Blame-Core.ps1')
. (Join-Path $PSScriptRoot 'Blame-Collect.ps1')

$consoleEncoding = [Console]::OutputEncoding
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false   # accents in app names
try {
$now = Get-Date
$onset = $null
$from = $now.AddDays(-$Days)
if ($Since) {
    $onset = ConvertTo-BlameOnset $Since
    if ($onset.AddDays(-1) -gt $now) { throw "'$Since' is in the future." }
    if ($onset.AddDays(-10) -lt $from) { $from = $onset.AddDays(-10) }
}
$evidence = Get-BlameEvidence -Since $from
$problems = @(Get-BlameReport -Problems $evidence.Problems -Changes $evidence.Changes -Coverage $evidence.Coverage)
$recent = @(if ($onset) { Get-BlameRecentChanges -Changes $evidence.Changes -Onset $onset })
$current = Get-BlameNow

function Format-Time([datetime]$Time, [bool]$DayOnly = $false) { $Time.ToString($(if ($DayOnly) { 'yyyy-MM-dd' } else { 'yyyy-MM-dd HH:mm' }), [Globalization.CultureInfo]::InvariantCulture) }

if ($Json) {
    # Dates as text: PowerShell 5.1 would otherwise write /Date(...)/.
    $lead = { [pscustomobject]@{ time = Format-Time $_.Time $_.DayOnly; type = $_.Type; name = $_.Name; detail = $_.Detail } }
    [pscustomobject]@{
        from = Format-Time $from; to = Format-Time $now
        problems = @($problems | ForEach-Object { [pscustomobject]@{ type = $_.Type; name = $_.Name; count = $_.Count; module = $_.Module; drive = $_.Drive; first = Format-Time $_.First; last = Format-Time $_.Last
            startKnown = $_.Start -eq 'known'; dataAtRisk = $_.DataAtRisk
            leads = @($_.Leads | ForEach-Object { (& $lead) | Add-Member confidence $_.Confidence -PassThru | Add-Member why $_.Why -PassThru }) } })
        changesBeforeSince = @($recent | ForEach-Object $lead)
        now = $current | Select-Object @{ n = 'LastStart'; e = { Format-Time $_.LastStart } }, * -ExcludeProperty LastStart
        notes = @($evidence.Notes)
    } | ConvertTo-Json -Depth 6
    return
}

"PC-BLAME  $(Format-Time $from) to $(Format-Time $now)   (read-only)"
''
'PROBLEMS'
if (-not $problems) { '  None recorded. Slowness usually leaves no record: use -Since.' }
foreach ($p in @($problems | Select-Object -First 15)) {
    "  [$($p.Type)] $($p.Name)  x$($p.Count)  first $(Format-Time $p.First), last $(Format-Time $p.Last)"
    $where = @($(if ($p.Drive) { "app on $($p.Drive)" }), $(if ($p.Module) { "most often in $($p.Module)" })) | Where-Object { $_ }
    if ($where) { "      $($where -join ', ')" }
    if ($p.DataAtRisk) { '      ! Possible hardware or disk trouble. Back up important files first.' }
    elseif ($p.Start -eq 'unknown') { '      Start unknown: already happening when the log begins.' }
    elseif (-not $p.Leads) { '      No matching change found in the 72 h before.' }
    foreach ($l in @($p.Leads)) { "      $($l.Confidence.ToUpper()) lead: $(Format-Time $l.Time $l.DayOnly) [$($l.Type)] $($l.Name) $($l.Detail) ($($l.Why))" }
}
if ($problems.Count -gt 15) { "  ... and $($problems.Count - 15) more (use -Json)" }
if ($onset) {
    ''
    "CHANGES IN THE 72 H BEFORE $(Format-Time $onset)  (drivers first; no time = that day, maybe after the start)"
    if (-not $recent) { '  None recorded.' }
    foreach ($c in @($recent | Select-Object -First 30)) { "  $(Format-Time $c.Time $c.DayOnly) [$($c.Type)] $($c.Name) $($c.Detail)" }
    if ($recent.Count -gt 30) { "  ... and $($recent.Count - 30) more (use -Json)" }
}
''
'RIGHT NOW'
"  Memory used: $($current.MemoryUsedPercent)%   System drive free: $($current.SystemDriveFreeGB) GB ($($current.SystemDriveFreePercent)%)   Last start: $(Format-Time $current.LastStart)"
"  Most CPU:    $(@($current.TopCpu | ForEach-Object { "$($_.Name) $($_.CpuPercent.ToString([Globalization.CultureInfo]::InvariantCulture))%" }) -join ', ')"
"  Most memory: $(@($current.TopMemory | ForEach-Object { "$($_.Name) $($_.MemoryMB) MB" }) -join ', ')"
if ($evidence.Notes) { ''; 'LIMITS'; $evidence.Notes | ForEach-Object { "  $_" } }
''
'A lead is a coincidence in time, not proof. Confirm by undoing one change and watching.'
} finally { [Console]::OutputEncoding = $consoleEncoding }
