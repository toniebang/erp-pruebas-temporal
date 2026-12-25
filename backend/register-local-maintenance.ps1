# Ejecutar una vez desde la cuenta de Windows que utiliza el ERP local.
$ErrorActionPreference = 'Stop'
$name = 'OhadaERP-LimpiezaLocal'
$python = (Resolve-Path -LiteralPath "$PSScriptRoot\.venv\Scripts\pythonw.exe").Path
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $python -WorkingDirectory $PSScriptRoot `
    -Argument '-B manage.py maintain_local_erp'
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings `
    -Description 'OhadaERP local: limpia solo cache, claves y tokens caducados cada cinco minutos.'
