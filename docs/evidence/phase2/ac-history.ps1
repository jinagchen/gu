param([Parameter(Mandatory)][string]$Since)
$ErrorActionPreference = 'Stop'
$start = [DateTimeOffset]::Parse($Since).LocalDateTime
# Query the provider rather than treating a failed event query as zero switches.
$provider = 'Microsoft-Windows-Kernel-Power'
$event = Get-WinEvent -FilterHashtable @{LogName='System';ProviderName=$provider;Id=105} -MaxEvents 1
$oldest = Get-WinEvent -LogName System -Oldest -MaxEvents 1
if ($oldest.TimeCreated -gt $start) {throw 'System log does not cover the run'}
if ($event.TimeCreated -ge $start) {throw "Power source event at $($event.TimeCreated.ToString('o'))"}
[pscustomobject]@{
    since=$Since
    last105=$event.TimeCreated.ToString('o')
    checked=(Get-Date).ToString('o')
} | ConvertTo-Json -Compress
