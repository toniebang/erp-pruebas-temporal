# Copias de seguridad del ERP local cada 6 horas (D-264). Ejecutar una vez desde la cuenta
# de Windows que utiliza el ERP local. Pide la contraseña del usuario postgres para crear el
# rol erp_backup, completa backend\.env y registra la tarea. Se puede repetir sin problema.
$ErrorActionPreference = 'Stop'
$envFile = Join-Path $PSScriptRoot '.env'
$python = (Resolve-Path -LiteralPath "$PSScriptRoot\.venv\Scripts\python.exe").Path
$pythonw = (Resolve-Path -LiteralPath "$PSScriptRoot\.venv\Scripts\pythonw.exe").Path

if (-not (Select-String -LiteralPath $envFile -Pattern '^BACKUP_DATABASE_URL=' -Quiet)) {
    $psql = Get-ChildItem "$env:ProgramFiles\PostgreSQL\*\bin\psql.exe" |
        Sort-Object { [int]$_.Directory.Parent.Name } | Select-Object -Last 1
    if (-not $psql) { throw 'No se encuentra psql.exe en Archivos de programa\PostgreSQL.' }
    # Base, host y puerto, los de la aplicación: se copia la misma base que usa el ERP.
    $match = Select-String -LiteralPath $envFile -Pattern '^DATABASE_URL=.*@([^/:]+)(?::(\d+))?/([A-Za-z0-9_]+)'
    if (-not $match) { throw 'No se entiende DATABASE_URL en backend\.env.' }
    $dbHost, $dbPort, $dbName = $match.Matches[0].Groups[1..3].Value
    if (-not $dbPort) { $dbPort = '5432' }
    $folder = "$env:USERPROFILE\OhadaERP-copias"
    if (Test-Path -LiteralPath "$folder\database") {
        throw "Ya hay copias en $folder. Recupera las lineas BACKUP_ de backend\.env con su clave, o mueve la carpeta a otro sitio."
    }
    $password = & $python -c 'import secrets; print(secrets.token_hex(24))'
    $key = & $python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
    $secure = Read-Host 'Contrasena del usuario postgres de PostgreSQL' -AsSecureString
    $env:PGPASSWORD = [Net.NetworkCredential]::new('', $secure).Password
    try {
        # Por la entrada estándar: en los argumentos la contraseña sería visible.
        # SET: que la contraseña nueva no quede en el registro del servidor.
        @"
SET log_statement = 'none';
SET log_min_error_statement = 'panic';
SELECT 'CREATE ROLE erp_backup' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'erp_backup') \gexec
ALTER ROLE erp_backup LOGIN PASSWORD '$password' NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT pg_read_all_data TO erp_backup;
"@ | & $psql.FullName -h $dbHost -p $dbPort -U postgres -d postgres -w -q -v ON_ERROR_STOP=1
        if ($LASTEXITCODE -ne 0) { throw 'No se ha podido crear el rol erp_backup.' }
    } finally {
        Remove-Item Env:PGPASSWORD
    }
    $folder = $folder.Replace('\', '/')
    $bin = $psql.DirectoryName.Replace('\', '/')
    $lines = @(
        '', '# Copias de seguridad (docs/copias-de-seguridad.md)',
        "BACKUP_DATABASE_URL=postgres://erp_backup:$password@${dbHost}:$dbPort/$dbName",
        "BACKUP_DIR=$folder", "BACKUP_ENCRYPTION_KEYS=$key", "BACKUP_PG_BIN=$bin"
    )
    # Sin BOM y sin cambiar lo que ya hay en el archivo.
    [IO.File]::AppendAllText($envFile, ($lines -join "`n") + "`n", [Text.UTF8Encoding]::new($false))
    Write-Host 'Guarda BACKUP_ENCRYPTION_KEYS (backend\.env) fuera de este equipo:'
    Write-Host 'sin esa clave las copias no se pueden abrir.'
}

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $pythonw -WorkingDirectory $PSScriptRoot `
    -Argument '-B manage.py backup_erp --verbosity 0'
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Hours 6)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName 'OhadaERP-CopiaLocal' -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force `
    -Description 'OhadaERP local: copia de seguridad cifrada cada 6 horas.' | Out-Null
Write-Host 'Tarea OhadaERP-CopiaLocal registrada. La primera copia se hace en un minuto.'
