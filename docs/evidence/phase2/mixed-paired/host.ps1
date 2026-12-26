$cpu=Get-CimInstance Win32_Processor
$cpu | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,CurrentClockSpeed,LoadPercentage
Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory
Get-CimInstance Win32_Battery | Select-Object BatteryStatus,EstimatedChargeRemaining
powercfg /getactivescheme
Get-CimInstance -Namespace root/wmi MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | Select-Object InstanceName,CurrentTemperature
Get-CimInstance Win32_PerfFormattedData_PerfProc_Process | Sort-Object PercentProcessorTime -Descending | Select-Object -First 12 Name,PercentProcessorTime,IODataBytesPersec
Get-PSDrive D
