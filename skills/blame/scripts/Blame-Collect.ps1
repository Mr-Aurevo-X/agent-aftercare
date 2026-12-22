# Reads what Windows recorded. Read-only: nothing here writes to the PC or the network.

function Get-BlameEvidence([datetime]$Since, [int]$MaxPerSource = 5000) {
    $changes = New-Object System.Collections.ArrayList
    $problems = New-Object System.Collections.ArrayList
    $notes = New-Object System.Collections.ArrayList
    $coverage = @{}

    $logStart = @{}
    foreach ($log in 'System', 'Application', 'Microsoft-Windows-Kernel-PnP/Configuration', 'Microsoft-Windows-AppXDeploymentServer/Operational') {
        try { $logStart[$log] = (Get-WinEvent -LogName $log -Oldest -MaxEvents 1 -ErrorAction Stop).TimeCreated }
        catch { $logStart[$log] = $null }
        if ($logStart[$log] -and $logStart[$log] -gt $Since) { [void]$notes.Add("Log '$log' only goes back to $($logStart[$log].ToString('yyyy-MM-dd HH:mm')).") }
    }

    # Returns events and records from which date this source can be trusted.
    function Read-Source([string]$Label, [string]$Log, [string]$Provider, [int[]]$Ids, [string[]]$Covers) {
        $filter = @{ LogName = $Log; ProviderName = $Provider; StartTime = $Since }
        if ($Ids) { $filter.Id = $Ids }
        $from = $Since
        if ($logStart[$Log] -and $logStart[$Log] -gt $from) { $from = $logStart[$Log] }
        $found = @()
        try {
            $found = @(Get-WinEvent -FilterHashtable $filter -MaxEvents $MaxPerSource -ErrorAction Stop)
            if ($found.Count -ge $MaxPerSource) {
                $from = $found[-1].TimeCreated
                [void]$notes.Add("$Label`: too many events, only read back to $($from.ToString('yyyy-MM-dd HH:mm')).")
            }
        } catch {
            if ($_.FullyQualifiedErrorId -notlike 'NoMatchingEventsFound*') {
                [void]$notes.Add("$Label`: NOT CHECKED ($($_.Exception.Message))")
                $from = [datetime]::MaxValue
            }
        }
        foreach ($type in $Covers) { if (-not $coverage.ContainsKey($type) -or $coverage[$type] -lt $from) { $coverage[$type] = $from } }
        return , $found
    }
    function Prop($Event, [int]$Index) { if ($Event.Properties.Count -gt $Index) { "$($Event.Properties[$Index].Value)".Trim() } else { '' } }

    # --- changes ---
    foreach ($e in (Read-Source 'Windows Update' 'System' 'Microsoft-Windows-WindowsUpdateClient' 19)) {
        $update = New-BlameUpdate $e.TimeCreated (Prop $e 0)
        if ($update) { [void]$changes.Add($update) } }
    foreach ($e in (Read-Source 'Installers' 'Application' 'MsiInstaller' (1033, 1034, 1036))) {
        if ($e.Id -ne 1036 -and (Prop $e 3) -ne '0') { continue }
        $what = @{ 1033 = 'installed'; 1034 = 'removed'; 1036 = 'patched' }[$e.Id]
        [void]$changes.Add((New-BlameChange $e.TimeCreated 'app' (Prop $e 0) "$what, version $(Prop $e 1)")) }
    foreach ($e in (Read-Source 'New services' 'System' 'Service Control Manager' 7045)) {
        $path = (Prop $e 1)
        $type = if ($path -match '\.sys\b') { 'kernel-service' } else { 'service' }
        [void]$changes.Add((New-BlameChange $e.TimeCreated $type (Prop $e 0) (Split-Path ($path -replace '"', '' -replace '(\.(exe|sys|dll)).*$', '$1') -Leaf -ErrorAction SilentlyContinue))) }
    foreach ($e in (Read-Source 'Drivers' 'Microsoft-Windows-Kernel-PnP/Configuration' 'Microsoft-Windows-Kernel-PnP' 400)) {
        # Microsoft's own drivers are set up each time a device is plugged in: not a driver change.
        if ((Prop $e 5) -in 'Microsoft', '') { continue }
        [void]$changes.Add((New-BlameChange $e.TimeCreated 'driver' "$(Prop $e 5) $(Prop $e 1)" "version $(Prop $e 4)")) }
    foreach ($e in (Read-Source 'Store apps' 'Microsoft-Windows-AppXDeploymentServer/Operational' 'Microsoft-Windows-AppXDeployment-Server' 400)) {
        $package = (Prop $e 1) -split '_'
        if ($package.Count -lt 2) { continue }
        [void]$changes.Add((New-BlameChange $e.TimeCreated 'store-app' $package[0] "version $($package[1])")) }
    $uninstall = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\*', 'Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    foreach ($key in @($uninstall | ForEach-Object { "HKLM:\$_"; "HKCU:\$_" })) {
        foreach ($item in @(Get-ItemProperty $key -ErrorAction SilentlyContinue)) {
            $name = $item.PSObject.Properties['DisplayName']; $date = $item.PSObject.Properties['InstallDate']
            if (-not $name -or -not $name.Value -or -not $date) { continue }
            $day = [datetime]::MinValue
            if (-not [datetime]::TryParseExact("$($date.Value)", 'yyyyMMdd', [Globalization.CultureInfo]::InvariantCulture, 'None', [ref]$day)) { continue }
            if ($day -lt $Since.Date) { continue }
            $version = $item.PSObject.Properties['DisplayVersion']
            [void]$changes.Add((New-BlameChange $day 'app' "$($name.Value)" $(if ($version) { "installed or updated, version $($version.Value)" } else { 'installed or updated' }) -DayOnly)) }
    }

    # --- problems ---
    foreach ($e in (Read-Source 'App crashes' 'Application' 'Application Error' 1000 'app-crash')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'app-crash' (Prop $e 0) (Prop $e 3) (Prop $e 10))) }
    foreach ($e in (Read-Source 'App freezes' 'Application' 'Application Hang' 1002 'app-hang')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'app-hang' (Prop $e 0) '' (Prop $e 5))) }
    foreach ($e in (Read-Source 'Service crashes' 'System' 'Service Control Manager' (7031, 7034) 'service-crash')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'service-crash' (Prop $e 0))) }
    foreach ($e in (Read-Source 'Blue screens' 'System' 'Microsoft-Windows-WER-SystemErrorReporting' 1001 'bluescreen')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'bluescreen' ((Prop $e 0) -split ' ')[0])) }
    foreach ($e in (Read-Source 'Power losses' 'System' 'Microsoft-Windows-Kernel-Power' 41 'unexpected-shutdown')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'unexpected-shutdown' 'PC stopped without shutting down')) }
    foreach ($e in (Read-Source 'GPU resets' 'System' 'Display' 4101 'gpu-reset')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'gpu-reset' (Prop $e 0) (Prop $e 0))) }
    foreach ($e in (Read-Source 'Hardware errors' 'System' 'Microsoft-Windows-WHEA-Logger' $null 'hardware-error')) {
        if ($e.Level -in 1, 2, 3) { [void]$problems.Add((New-BlameProblem $e.TimeCreated 'hardware-error' "WHEA event $($e.Id)")) } }
    $disks = @{}
    try { Get-CimInstance Win32_DiskDrive -ErrorAction Stop | ForEach-Object {
            $letters = @(Get-CimAssociatedInstance $_ -ResultClassName Win32_DiskPartition | ForEach-Object { Get-CimAssociatedInstance $_ -ResultClassName Win32_LogicalDisk } | ForEach-Object DeviceID)
            $disks["$($_.Index)"] = "$($_.Model) $($letters -join ' ')".Trim() } }
    catch { [void]$notes.Add('Disk names could not be read.') }
    $diskText = @{ 7 = 'bad block'; 11 = 'controller error'; 51 = 'paging error'; 153 = 'operation retried' }
    foreach ($e in (Read-Source 'Disk errors' 'System' 'disk' (7, 11, 51, 153) 'disk-error')) {
        $name = Prop $e 0
        if ($name -match 'Harddisk(\d+)') {
            # Disk numbers can move between restarts, so the model is only a hint.
            $number = $Matches[1]; $name = "disk $number"
            if ($disks[$number]) { $name += " (today: $($disks[$number]))" } }
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'disk-error' "$name, $($diskText[[int]$e.Id])")) }
    foreach ($e in (Read-Source 'File system damage' 'System' 'Ntfs' 55 'filesystem-damage')) {
        [void]$problems.Add((New-BlameProblem $e.TimeCreated 'filesystem-damage' "volume $(Prop $e 0)")) }

    [pscustomobject]@{ Changes = $changes.ToArray(); Problems = $problems.ToArray(); Coverage = $coverage; Notes = $notes.ToArray() }
}

function Get-BlameNow {
    $os = Get-CimInstance Win32_OperatingSystem
    $cores = [Environment]::ProcessorCount
    $before = @{}
    Get-Process | ForEach-Object { if ($null -ne $_.CPU) { $before[$_.Id] = $_.CPU } }
    $watch = [Diagnostics.Stopwatch]::StartNew()
    Start-Sleep -Seconds 3
    $after = @(Get-Process | Where-Object { $_.Id -ne $PID -and $_.Id -ne 0 })
    $seconds = $watch.Elapsed.TotalSeconds
    $groups = $after | Group-Object ProcessName | ForEach-Object {
        $cpu = 0.0
        foreach ($p in $_.Group) { if ($null -ne $p.CPU -and $before.ContainsKey($p.Id)) { $cpu += [Math]::Max(0, $p.CPU - $before[$p.Id]) } }
        [pscustomobject]@{ Name = $_.Name; CpuPercent = [Math]::Round(100 * $cpu / $seconds / $cores, 1)
            MemoryMB = [int](($_.Group | Measure-Object PrivateMemorySize64 -Sum).Sum / 1MB) }
    }
    $system = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$($env:SystemDrive)'"
    [pscustomobject]@{
        LastStart = $os.LastBootUpTime
        MemoryUsedPercent = [int](100 * (1 - $os.FreePhysicalMemory / $os.TotalVisibleMemorySize))
        SystemDriveFreeGB = [Math]::Round($system.FreeSpace / 1GB, 1)
        SystemDriveFreePercent = [int](100 * $system.FreeSpace / $system.Size)
        TopCpu = @($groups | Where-Object CpuPercent -gt 0 | Sort-Object CpuPercent -Descending | Select-Object -First 5)
        TopMemory = @($groups | Sort-Object MemoryMB -Descending | Select-Object -First 5)
    }
}
