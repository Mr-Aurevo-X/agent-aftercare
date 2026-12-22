# Pure logic: no access to the PC, so everything here can be tested with made-up events.

$script:SystemChange = 'driver', 'kernel-service', 'windows-update'
$script:HardwareProblem = 'disk-error', 'filesystem-damage', 'hardware-error'
$script:SystemProblem = 'bluescreen', 'unexpected-shutdown', 'gpu-reset'

function New-BlameChange([datetime]$Time, [string]$Type, [string]$Name, [string]$Detail = '', [switch]$DayOnly) {
    # The key says "same thing again": KB number for updates, name without volatile parts otherwise.
    $key = if ($Type -eq 'windows-update' -and $Name -match 'KB\d+') { $Matches[0] }
           elseif ($Type -in 'service', 'kernel-service') { $Name -replace '[0-9a-fA-F]{6,}', '' -replace '\d+', '' }
           else { $Name -replace '\(.*?\)', '' -replace '\bv?\d+(\.\d+)+\b', '' }
    [pscustomobject]@{ Time = $Time; Type = $Type; Name = $Name; Detail = $Detail; DayOnly = [bool]$DayOnly
        Key = "$Type|$($key.Trim().ToLowerInvariant())" }
}

function New-BlameUpdate([datetime]$Time, [string]$Title) {
    # Daily malware definitions and the monthly scan tool are not real changes to the PC.
    if ($Title -match 'KB2267602|KB890830|KB4052623') { return }
    # Windows Update also delivers Store apps, titled '9NBLGGH4LS1F-Publisher.App'.
    if ($Title -cmatch '^9[A-Z0-9]{11}-(.+)$') { return New-BlameChange $Time 'store-app' $Matches[1] }
    New-BlameChange $Time 'windows-update' $Title
}

function New-BlameProblem([datetime]$Time, [string]$Type, [string]$Name, [string]$Module = '', [string]$Path = '') {
    # Only the drive is kept: a full path can contain the user's name.
    $drive = if ($Path -match '^[a-zA-Z]:') { $Matches[0].ToUpperInvariant() } else { '' }
    [pscustomobject]@{ Time = $Time; Type = $Type; Name = $Name; Module = $Module; Drive = $drive }
}

function Merge-BlameChanges([object[]]$Changes) {
    # One entry per change and per day, keeping an exact time over a date-only one.
    $merged = foreach ($g in @($Changes | Where-Object { $_ } | Group-Object { "$($_.Key)|$($_.Time.ToString('yyyyMMdd'))" })) {
        $g.Group | Sort-Object DayOnly, Time | Select-Object -First 1
    }
    $days = @{}
    foreach ($c in @($merged)) { if ($c) { $days[$c.Key] = 1 + [int]$days[$c.Key] } }
    foreach ($c in @($merged)) { if ($c) { $c | Select-Object *, @{ n = 'Routine'; e = { $days[$c.Key] -ge 3 } } } }
}

function Test-BlameWindow($Change, [datetime]$Onset, [int]$Hours) {
    # A date-only change could have happened at any time that day.
    $Change.Time -le $Onset -and $Change.Time -ge $(if ($Change.DayOnly) { $Onset.AddHours(-$Hours).Date } else { $Onset.AddHours(-$Hours) })
}

function Test-BlameRelated($Problem, $Change) {
    $app = ($Problem.Name -replace '\.exe$', '' -replace '[^a-zA-Z0-9]', '').ToLowerInvariant()
    $what = ($Change.Name -replace '[^a-zA-Z0-9]', '').ToLowerInvariant()
    if ($Problem.Type -in 'app-crash', 'app-hang', 'service-crash' -and $app.Length -ge 5 -and $what.Length -ge 5 -and
        ($what.Contains($app) -or $app.Contains($what) -or ($Change.Detail -replace '[^a-zA-Z0-9]', '').ToLowerInvariant().Contains($app))) { return $true }
    if ($Change.Type -ne 'driver') { return $false }
    ($Problem.Module -match '^nv(wgf|ogl|lddm|d3d|api)' -and $what -like '*nvidia*') -or
    ($Problem.Module -match '^(ati|amd)' -and $what -match 'advancedmicro|amd') -or
    ($Problem.Module -match '^ig[dcx]' -and $what -like '*intel*')
}

function Get-BlameReport([object[]]$Problems, [object[]]$Changes, [hashtable]$Coverage) {
    $candidates = @(Merge-BlameChanges $Changes | Where-Object { -not $_.Routine })
    $report = foreach ($g in @($Problems | Where-Object { $_ } | Group-Object { "$($_.Type)|$($_.Name)" })) {
        $events = @($g.Group | Sort-Object Time)
        $first = $events[0]
        $known = $Coverage.ContainsKey($first.Type) -and $Coverage[$first.Type] -lt $first.Time.AddDays(-3)
        $hardware = $first.Type -in $script:HardwareProblem
        $leads = @()
        if ($known -and -not $hardware) {
            $leads = @(foreach ($c in $candidates) {
                if (-not (Test-BlameWindow $c $first.Time 72)) { continue }
                $close = Test-BlameWindow $c $first.Time 24
                $related = @($events | Where-Object { Test-BlameRelated $_ $c }).Count -gt 0
                $link = if ($related) { 4 } elseif ($c.Type -notin $script:SystemChange) { 0 } elseif ($first.Type -in $script:SystemProblem) { 2 } else { 1 }
                $score = $link + $(if ($close) { 2 } else { 1 })
                if ($link -eq 0 -or $score -lt 3) { continue }
                # One crash of one app after a system change is ordinary life, not a lead.
                if ($link -eq 1 -and $events.Count -eq 1) { continue }
                [pscustomobject]@{ Time = $c.Time; Type = $c.Type; Name = $c.Name; Detail = $c.Detail; DayOnly = $c.DayOnly; Score = $score
                    Confidence = $(if ($score -ge 5 -and $events.Count -gt 1) { 'strong' } else { 'possible' })
                    Why = $(if ($related) { 'same app or vendor' } else { 'system-level change' }) + $(if ($close) { ', less than 24 h before' } else { ', less than 72 h before' }) }
            })
            $leads = @($leads | Sort-Object @{ e = 'Score'; Descending = $true }, @{ e = 'Time'; Descending = $true } | Select-Object -First 5)
        }
        [pscustomobject]@{ Type = $first.Type; Name = $first.Name; Count = $events.Count
            Module = $(@($events | Where-Object Module | Group-Object Module | Sort-Object Count -Descending | Select-Object -First 1 -ExpandProperty Name) -join '')
            Drive = $events[-1].Drive
            First = $first.Time; Last = $events[-1].Time
            Start = $(if ($known) { 'known' } else { 'unknown' }); DataAtRisk = $hardware; Leads = $leads }
    }
    $rank = { if ($_.DataAtRisk) { 0 } elseif ($_.Type -in $script:SystemProblem) { 1 } else { 2 } }
    @($report | Where-Object { $_ } | Sort-Object @{ e = $rank }, @{ e = { @($_.Leads | Where-Object { $_.Confidence -eq 'strong' }).Count -eq 0 } }, @{ e = 'Count'; Descending = $true })
}

function Get-BlameRecentChanges([object[]]$Changes, [datetime]$Onset, [int]$Hours = 72) {
    $order = @{ 'driver' = 0; 'kernel-service' = 1; 'windows-update' = 2; 'app' = 3; 'service' = 4; 'store-app' = 5 }
    @(Merge-BlameChanges $Changes | Where-Object { -not $_.Routine -and (Test-BlameWindow $_ $Onset $Hours) } |
        Sort-Object @{ e = { $order[$_.Type] } }, @{ e = 'Time'; Descending = $true })
}

function ConvertTo-BlameOnset([string]$Text) {
    # Only unambiguous dates: 05/01 is January or May depending on the country.
    $culture = [Globalization.CultureInfo]::InvariantCulture
    $value = [datetime]::MinValue
    if ([datetime]::TryParseExact($Text, 'yyyy-MM-dd HH:mm', $culture, 'None', [ref]$value)) { return $value }
    if ([datetime]::TryParseExact($Text, 'yyyy-MM-dd', $culture, 'None', [ref]$value)) { return $value.AddDays(1) }
    throw "Use 'yyyy-MM-dd' or 'yyyy-MM-dd HH:mm', not '$Text'."
}
