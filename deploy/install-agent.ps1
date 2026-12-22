<#
.SYNOPSIS
  Instala o actualiza el AGENTE del Panel 2.0 en la máquina de un servidor DayZ: binario,
  token, panel.toml, tarea programada y comprobación de que publica en el central.

.DESCRIPTION
  Se ejecuta en la máquina del servidor DayZ, desde la carpeta descomprimida del zip
  SGPanel-Server, en una PowerShell de administrador. NO necesita Python ni abrir puertos:
  el agente solo hace conexiones salientes HTTPS al central y responde /healthz en loopback.

  - Convive con el panel local (C:\SGPanel) y con OTROS agentes de esta misma máquina:
    cada -ServerId tiene su carpeta (C:\SGPanel-Agent-<id>), su tarea
    (SimpleGroupPanel-Agent-<id>), su puerto (el primero libre desde 8444) y su id de
    agente (agent-<equipo>-<id>). Así dos agentes no chocan con solo cambiar -ServerId.
  - Un agente instalado con los valores de la 2.0 (C:\SGPanel-Agent, tarea
    SimpleGroupPanel-Agent, puerto 8444) se reconoce por el server_id de su panel.toml:
    reejecutar con el mismo -ServerId lo actualiza donde está, sin duplicarlo.
  - Si la carpeta de destino ya tiene un agente de OTRO servidor, el script se niega y
    dice qué parámetros cambiar (-InstallDir, -TaskName, -Port y -AgentId).
  - El token se genera aquí y no se imprime nunca; al final se imprime el bloque
    [[servers]] + [[agents]] (con el sha256 del token) para pegar en el panel.toml del central.
  - Si el agente ya está instalado, lo ACTUALIZA: cambia el binario y deja panel.toml como
    está, con una copia al lado (panel.toml.<fecha>.bak). Basta con -ServerId o -InstallDir:
    manda el fichero. Conserva el token (salvo -RotateToken) y la tarea con su cuenta.
  - Con -RewriteConfig guarda la copia y escribe panel.toml de nuevo, como en una instalación
    nueva: solo conserva el puerto, el id y el token.
  - [map] world_size sale de -WorldSize o, si no se da, de la tabla de mapas conocidos;
    con un mapa que no está en la tabla hay que pasar -WorldSize.

.PARAMETER ServerId
  Identificador corto y único del servidor (minúsculas, cifras, '-' y '_'). Es la base de
  los valores por defecto de -InstallDir, -TaskName y -AgentId.

.PARAMETER WorldSize
  Tamaño del mundo en metros (lo usa el central para colocar las posiciones en el mapa).
  Si no se da: chernarusplus 15360, enoch 12800, namalsk 12800. Para cualquier otro mapa
  es obligatorio.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install-agent.ps1 `
    -DayZDir "C:\DayZServer" -ProfileDir "C:\DayZServer\profiles" `
    -CentralUrl "https://panel.example.duckdns.org" -ServerId "nexo-1" -ServerName "Nexo Chernarus"

.EXAMPLE
  # Segundo agente en la misma máquina con otro -ServerId: carpeta, tarea, puerto e id salen de él.
  powershell -ExecutionPolicy Bypass -File install-agent.ps1 `
    -DayZDir "C:\DayZServer2" -ProfileDir "C:\DayZServer2\profiles" `
    -CentralUrl "https://panel.example.duckdns.org" -ServerId "nexo-2" -Mission "dayzOffline.namalsk"

.EXAMPLE
  # Actualizar un agente ya instalado.
  powershell -ExecutionPolicy Bypass -File install-agent.ps1 -ServerId nexo-1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install-agent.ps1 -ServerId nexo-1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$DayZDir,
    [string]$ProfileDir,
    [string]$CentralUrl,
    [string]$ServerId,
    [string]$ServerName,
    # Por defecto: el del panel.toml existente o agent-<equipo>-<ServerId>.
    [string]$AgentId,
    [string]$Mission = "dayzOffline.chernarusplus",
    [ValidateRange(0, 2147483647)][int]$InstanceId = 1,
    [string]$Map,
    # 0 o sin valor: el del panel.toml existente o el primero libre desde 8444.
    [int]$Port = 0,
    # Por defecto: SimpleGroupPanel-Agent-<ServerId> (SimpleGroupPanel-Agent en un agente de la 2.0).
    [string]$TaskName,
    # 0 o sin valor: la tabla de mapas conocidos (chernarusplus 15360, enoch 12800, namalsk 12800).
    [int]$WorldSize = 0,
    [string]$BattlEyeCfg,
    # Por defecto: C:\SGPanel-Agent-<ServerId> (C:\SGPanel-Agent en un agente de la 2.0).
    [string]$InstallDir,
    [switch]$RotateToken,
    [switch]$RewriteConfig,
    [switch]$NoTask,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$SourceDir = (Resolve-Path $PSScriptRoot).Path

# Valores de la 2.0: se siguen reconociendo para actualizar un agente ya instalado.
$LegacyInstallDir = "C:\SGPanel-Agent"
$LegacyTaskName = "SimpleGroupPanel-Agent"
$FirstPort = 8444

# Tamaño del mundo por mapa (metros). Si el mapa no está aquí, hace falta -WorldSize.
$WorldSizes = @{
    "chernarusplus" = 15360
    "enoch" = 12800
    "namalsk" = 12800
}

function Write-Step([string]$msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Write-Warn([string]$msg) { Write-Host "AVISO: $msg" -ForegroundColor Yellow }
function Stop-Install([string]$msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function ConvertTo-TomlString([string]$s) {
    return '"' + ($s.Replace('\', '\\').Replace('"', '\"')) + '"'
}

function Write-Utf8NoBom([string]$path, [string]$text) {
    [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding($false)))
}

# Solo Administradores (S-1-5-32-544) y SYSTEM (S-1-5-18); SIDs para no depender del idioma de Windows.
# Las banderas de herencia (OI)(CI) solo valen en una carpeta: en un fichero dejan la ACL vacía.
function Set-PrivateAcl([string]$path) {
    $flags = ""
    if (Test-Path -LiteralPath $path -PathType Container) { $flags = "(OI)(CI)" }
    $rights = "${flags}F"
    & icacls $path /inheritance:r /grant:r "*S-1-5-32-544:$rights" "*S-1-5-18:$rights" | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Warn "icacls falló en $path (código $LASTEXITCODE)" }
}

# --- Actualizar sin reescribir panel.toml (funciones iguales en los dos instaladores) ---

# Lo que dice un panel.toml según el propio panel, o $null si no es válido (el motivo sale por pantalla).
function Read-PanelConfig([string]$exe, [string]$path) {
    $json = & $exe check-config --config $path --json
    if ($LASTEXITCODE -ne 0) { return $null }
    return ($json | Out-String | ConvertFrom-Json)
}

# standalone, central o agent; si el fichero no es válido, se busca en el texto.
function Get-ConfigRole($config, [string]$path) {
    if ($config) { return $config.role }
    if ([IO.File]::ReadAllText($path) -match '(?m)^\s*mode\s*=\s*["''](agent|central)["'']') { return $Matches[1] }
    return "standalone"
}

# Copia panel.toml a su lado y devuelve la ruta; si ya hay una copia igual, vale esa. Lleva la
# clave de RCon: la copia recibe los permisos del original antes que el contenido.
function Save-ConfigCopy([string]$path) {
    $bytes = [IO.File]::ReadAllBytes($path)
    foreach ($old in Get-ChildItem -LiteralPath (Split-Path -Parent $path) -Filter "panel.toml.*.bak") {
        if ([Convert]::ToBase64String([IO.File]::ReadAllBytes($old.FullName)) -ceq [Convert]::ToBase64String($bytes)) { return $old.FullName }
    }
    $copy = "$path.$(Get-Date -Format 'yyyyMMdd-HHmmss').bak"
    [IO.File]::WriteAllText($copy, "")
    # Sin Get-Acl, que falla en la 5.1 abierta desde PowerShell 7. En la 7, estos métodos están en otra clase.
    $api = "System.IO.FileSystemAclExtensions" -as [type]
    if (-not $api) { $api = [IO.File] }
    $acl = New-Object Security.AccessControl.FileSecurity
    $acl.SetSecurityDescriptorSddlForm($api::GetAccessControl([IO.FileInfo]$path, "Access").GetSecurityDescriptorSddlForm("Access"), "Access")
    $api::SetAccessControl([IO.FileInfo]$copy, $acl)
    [IO.File]::WriteAllBytes($copy, $bytes)
    return $copy
}

# La tarea que arranca este exe: la de $TaskName o, si no es esa, la que sea.
function Find-InstalledTask([string]$exe) {
    @(Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) + @(Get-ScheduledTask -ErrorAction SilentlyContinue) |
        Where-Object { @($_.Actions | Where-Object { "$($_.Execute) $($_.Arguments)".IndexOf($exe, [StringComparison]::OrdinalIgnoreCase) -ge 0 }) } |
        Select-Object -First 1
}

# Para la tarea y espera a que termine: con `IgnoreNew`, arrancarla antes no hace nada.
function Stop-InstalledTask($task) {
    $task | Stop-ScheduledTask
    for ($i = 0; $i -lt 20; $i++) {
        if ((Get-ScheduledTask -TaskPath $task.TaskPath -TaskName $task.TaskName).State -ne "Running") { return }
        Start-Sleep -Milliseconds 500
    }
}

# Al actualizar manda panel.toml: los valores que se pasan no se usan, y se dice.
function Show-UnusedParameters($passed, [string[]]$names) {
    $unused = @($names | Where-Object { $passed.ContainsKey($_) } | ForEach-Object { "-$_" })
    if ($unused) {
        Write-Warn "No uso $($unused -join ', '): vale lo que dice panel.toml. Para cambiarlo, edítalo y reinicia la tarea, o repite con -RewriteConfig para escribirlo de nuevo."
    }
}

# --- Fin de las funciones comunes ---

# Mata SOLO el agente de esta instalación: la ruta del ejecutable tiene que ser exactamente
# la de $InstallDir. Comparar por prefijo mataba también C:\SGPanel-Agent2 desde
# C:\SGPanel-Agent.
function Stop-AgentProcess([string]$installDir) {
    $target = [IO.Path]::GetFullPath((Join-Path $installDir "sgpanel-server.exe"))
    $procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq "sgpanel-server.exe" }
    foreach ($proc in $procs) {
        $exePath = $proc.ExecutablePath
        if (-not $exePath) { continue }
        if ([string]::Equals([IO.Path]::GetFullPath($exePath), $target, [StringComparison]::OrdinalIgnoreCase)) {
            Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
            Wait-Process -Id $proc.ProcessId -Timeout 15 -ErrorAction SilentlyContinue
            Write-Host "  Detenido el agente de $installDir (PID $($proc.ProcessId))"
        }
    }
}

function New-AgentToken([string]$exe) {
    foreach ($line in & $exe agent-token) { if ($line -match '^token:\s*(\S+)') { return $Matches[1] } }
    Stop-Install "No se pudo generar el token."
}

# Datos del panel.toml del agente que hacen falta para no duplicar ni pisar otra instalación.
# Se lee por secciones: `port` también existe en [rcon] y ahí es el de BattlEye, no el del agente.
function Read-AgentConfig([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    $info = @{ Path = (Resolve-Path -LiteralPath $path).Path }
    $section = ""
    foreach ($line in Get-Content -LiteralPath $path) {
        if ($line -match '^\s*\[([^\]]+)\]') { $section = $Matches[1].Trim().ToLowerInvariant(); continue }
        if ($section -eq "server" -and $line -match '^\s*port\s*=\s*(\d+)') { $info.Port = [int]$Matches[1] }
        if ($section -eq "agent" -and $line -match '^\s*server_id\s*=\s*["'']([^"'']*)["'']') { $info.ServerId = $Matches[1] }
        if ($section -eq "agent" -and $line -match '^\s*id\s*=\s*["'']([^"'']*)["'']') { $info.AgentId = $Matches[1] }
    }
    return $info
}

# Primer puerto libre desde 8444: ni lo usa otro agente instalado en esta máquina (las
# carpetas SGPanel-Agent* de C:\ y las hermanas de la de este agente) ni está escuchando algo.
function Get-FreeAgentPort([string]$installDir) {
    $used = @{}
    $roots = @("C:\")
    $parent = Split-Path -Parent $installDir -ErrorAction SilentlyContinue
    if ($parent) { $roots += $parent }
    foreach ($root in ($roots | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $agentDirs = Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like "SGPanel-Agent*" }
        foreach ($dir in @($agentDirs)) {
            $cfg = Read-AgentConfig (Join-Path $dir.FullName "panel.toml")
            if ($cfg -and $cfg.Port) { $used[[int]$cfg.Port] = $true }
        }
    }
    try {
        foreach ($conn in Get-NetTCPConnection -State Listen -ErrorAction Stop) { $used[[int]$conn.LocalPort] = $true }
    } catch { }
    $candidate = $FirstPort
    while ($used.ContainsKey($candidate)) { $candidate++ }
    return $candidate
}

if (-not $NoTask -or $Uninstall) {
    if (-not (Test-Admin)) { Stop-Install "Ejecuta esta PowerShell como administrador (o usa -NoTask)." }
}

# --- 0. Carpeta, tarea, puerto e id: se derivan de -ServerId si no se dan ---
$existing = $null
if ($InstallDir) {
    $existing = Read-AgentConfig (Join-Path $InstallDir "panel.toml")
} elseif ($ServerId) {
    $legacy = Read-AgentConfig (Join-Path $LegacyInstallDir "panel.toml")
    if ($legacy -and $legacy.ServerId -eq $ServerId) {
        # Agente instalado con los valores de la 2.0: se actualiza donde está.
        $InstallDir = $LegacyInstallDir
        $existing = $legacy
    } else {
        $InstallDir = "C:\SGPanel-Agent-$ServerId"
        $existing = Read-AgentConfig (Join-Path $InstallDir "panel.toml")
    }
} else {
    # Sin -ServerId ni -InstallDir: la carpeta de la 2.0.
    $InstallDir = $LegacyInstallDir
    $existing = Read-AgentConfig (Join-Path $InstallDir "panel.toml")
}

if (-not $ServerId -and $existing) { $ServerId = $existing.ServerId }
if ($existing -and $existing.ServerId -and $ServerId -and $existing.ServerId -ne $ServerId) {
    Stop-Install ("En '$InstallDir' ya hay un agente del servidor '$($existing.ServerId)' y este es '$ServerId'. " +
        "Dos agentes en la misma máquina necesitan valores distintos: pasa -InstallDir, -TaskName, -Port y -AgentId " +
        "(o usa otro -ServerId solo, para que salgan de él). La instalación anterior no se ha tocado.")
}

if (-not $TaskName) {
    if ($InstallDir -eq $LegacyInstallDir) { $TaskName = $LegacyTaskName }
    else { $TaskName = "${LegacyTaskName}-${ServerId}" }
}
if ($Port -le 0) {
    if ($existing -and $existing.Port) { $Port = [int]$existing.Port }
    else { $Port = Get-FreeAgentPort $InstallDir }
}
if (-not $AgentId) {
    if ($existing -and $existing.AgentId) { $AgentId = $existing.AgentId }
    else { $AgentId = "agent-$($env:COMPUTERNAME.ToLowerInvariant())-$ServerId" }
}

if ($Uninstall) {
    if (Test-Path -LiteralPath $InstallDir) { $InstallDir = (Resolve-Path -LiteralPath $InstallDir).Path }
    Write-Step "Quitando la tarea '$TaskName'"
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Stop-AgentProcess $InstallDir
    Write-Host "Hecho. $InstallDir se conserva (bórrala a mano si ya no la quieres). Quita también sus bloques del central."
    exit 0
}

# --- 1. ¿Instalación nueva o actualización? ---
$NewExe = Join-Path $SourceDir "sgpanel-server.exe"
if (-not (Test-Path -LiteralPath $NewExe)) { Stop-Install "No encuentro sgpanel-server.exe. Ejecuta el script desde la carpeta descomprimida del zip SGPanel-Server." }
$Config = $null
$newToken = ""
if ($existing) {
    # Con -RotateToken se valida ya con el token nuevo: vale aunque se haya perdido el fichero del viejo.
    $envToken = $env:SGPANEL_AGENT_TOKEN
    if ($RotateToken) { $newToken = New-AgentToken $NewExe; $env:SGPANEL_AGENT_TOKEN = $newToken }
    try { $Config = Read-PanelConfig $NewExe $existing.Path } finally { $env:SGPANEL_AGENT_TOKEN = $envToken }
    if ((Get-ConfigRole $Config $existing.Path) -ne "agent") {
        Stop-Install "En $InstallDir hay un panel, no un agente: se actualiza con install-windows.ps1. No he tocado nada."
    }
    if (-not $Config -and -not $RewriteConfig) {
        Stop-Install ("$($existing.Path) no es válido (el motivo está arriba). Corrígelo y repite, usa -RotateToken si lo que falla " +
            "es el token, o -RewriteConfig para escribirlo de nuevo. No he tocado nada.")
    }
}
$Keep = $Config -and -not $RewriteConfig
if ($Keep -and $RotateToken -and ($envToken -or -not $Config.token_file)) {
    Stop-Install "El token de este agente no sale de un fichero, sino de la variable SGPANEL_AGENT_TOKEN: cámbialo allí. No he tocado nada."
}

if (-not $Keep) {
    if (-not $DayZDir -or -not $ProfileDir) { Stop-Install "Faltan -DayZDir (carpeta del servidor) y -ProfileDir (carpeta de -profiles=)." }
    if (-not $CentralUrl) { Stop-Install "Falta -CentralUrl (p. ej. https://panel.example.duckdns.org)." }
    if (-not $ServerId) { Stop-Install "Falta -ServerId (identificador corto y único del servidor, p. ej. nexo-1)." }
    if ($ServerId -notmatch '^[a-z0-9][a-z0-9_-]{0,63}$') { Stop-Install "-ServerId solo admite minúsculas, cifras, '-' y '_' (es '$ServerId')." }
    if ($AgentId -notmatch '^[a-z0-9][a-z0-9_-]{0,63}$') { Stop-Install "-AgentId solo admite minúsculas, cifras, '-' y '_' (es '$AgentId')." }
    $CentralUrl = $CentralUrl.TrimEnd('/')
    if ($CentralUrl -notmatch '^https://' -and $CentralUrl -notmatch '^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$') {
        Stop-Install "-CentralUrl debe ser https:// (solo se admite http:// en loopback)."
    }
    if (-not $ServerName) { $ServerName = $ServerId }
    if (-not $Map) { $Map = ($Mission -split '\.')[-1] }
    $mapKey = $Map.ToLowerInvariant()
    if ($WorldSize -le 0) {
        if ($WorldSizes.ContainsKey($mapKey)) { $WorldSize = [int]$WorldSizes[$mapKey] }
        else {
            Stop-Install ("No conozco el tamaño del mundo del mapa '$Map', y sin él el central coloca mal las " +
                "posiciones. Pasa -WorldSize (metros). Conocidos: chernarusplus 15360, enoch 12800, namalsk 12800.")
        }
    }
    $DayZDir = (Resolve-Path $DayZDir).Path
    $ProfileDir = (Resolve-Path $ProfileDir).Path
}

# La carpeta se crea con los parámetros ya validados: si falta -WorldSize (o cualquier otro),
# el script se para sin dejar una instalación a medias.
if (-not (Test-Path -LiteralPath $InstallDir)) { New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null }
$InstallDir = (Resolve-Path -LiteralPath $InstallDir).Path
$ConfigPath = Join-Path $InstallDir "panel.toml"
$TokenPath = Join-Path $InstallDir "agent.token"
$DataDir = Join-Path $InstallDir "data"
$Exe = Join-Path $InstallDir "sgpanel-server.exe"

# Al actualizar, la tarea también se queda como está: con su nombre y su cuenta.
$Task = $null
if ($Keep -and -not $NoTask) {
    $Task = Find-InstalledTask $Exe
    if ($Task) { $TaskName = $Task.TaskName }
    elseif (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-Install "La tarea '$TaskName' no arranca ${Exe}. Pasa otro -TaskName, o -NoTask si este agente se arranca de otra forma. No he tocado nada."
    }
}

if ($existing) {
    # Si la tarea se registra más abajo, la carpeta se hace privada antes de copiar nada.
    if (-not $NoTask -and -not $Task) { Set-PrivateAcl $InstallDir }
    $copy = Save-ConfigCopy $ConfigPath
    if ($Keep) { Write-Step "Ya hay un agente en ${InstallDir}: actualizo el programa y dejo panel.toml como está" }
    Write-Host "  Copia de panel.toml: $copy"
}
if ($Keep) {
    Show-UnusedParameters $PSBoundParameters @("DayZDir", "ProfileDir", "CentralUrl", "AgentId", "Mission", "InstanceId", "Port", "WorldSize", "BattlEyeCfg")
}

# --- 2. Binario ---
if (-not $NoTask) {
    if ($Task) { Stop-InstalledTask $Task }
    elseif (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    }
}
if ($InstallDir -ne $SourceDir) {
    Write-Step "Copiando el agente a $InstallDir"
    Stop-AgentProcess $InstallDir
    Copy-Item -LiteralPath $NewExe -Destination $InstallDir -Force
}

if (-not $Keep) {
    # --- 3. Rutas del servidor DayZ ---
    Write-Step "Comprobando rutas del servidor DayZ"
    $PlayersDb = Join-Path $DayZDir "mpmissions\$Mission\storage_$InstanceId\players.db"
    if (-not (Test-Path $PlayersDb)) { Write-Warn "No existe $PlayersDb. ¿Es -Mission la misión del servidor?" }
    $GroupsJson = Join-Path (Split-Path -Parent $PlayersDb) "SimpleGroup\groups.json"
    if (-not (Test-Path $GroupsJson)) { Write-Warn "No existe $GroupsJson. Comprueba -Mission e -InstanceId si el guardado ya tiene grupos." }
    $adm = Get-ChildItem -Path $ProfileDir -Filter *.ADM -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($adm) { Write-Host "  Último .ADM: $($adm.Name)" } else { Write-Warn "No hay .ADM en $ProfileDir. ¿Arranca el servidor con -adminlog?" }
    $heartbeat = Join-Path $ProfileDir "StorageLogger\status.json"
    if (-not (Test-Path $heartbeat)) { Write-Warn "No existe ${heartbeat}: sin StorageLogger (-servermod) el central verá el servidor como «caído»." }

    # --- 4. RCon desde la config de BattlEye ---
    Write-Step "Buscando la config de BattlEye"
    $rconPort = 0; $rconPassword = ""
    $cfgCandidates = @()
    if ($BattlEyeCfg) { $cfgCandidates += $BattlEyeCfg }
    foreach ($dir in @((Join-Path $ProfileDir "BattlEye"), (Join-Path $DayZDir "battleye"), $ProfileDir)) {
        if (Test-Path $dir) {
            $cfgCandidates += Get-ChildItem -Path $dir -Filter "BEServer_x64*.cfg" -ErrorAction SilentlyContinue |
                Sort-Object @{ Expression = { $_.Name -like "*_active_*" } }, @{ Expression = "LastWriteTime"; Descending = $true } |
                ForEach-Object { $_.FullName }
        }
    }
    foreach ($cfgFile in $cfgCandidates) {
        if (-not (Test-Path $cfgFile)) { continue }
        foreach ($line in Get-Content -Path $cfgFile) {
            if ($line -match '^\s*RConPassword\s+(\S+)') { $rconPassword = $Matches[1] }
            if ($line -match '^\s*RConPort\s+(\d+)') { $rconPort = [int]$Matches[1] }
        }
        if ($rconPassword) { Write-Host "  RCon leído de $cfgFile (puerto $rconPort)"; break }
    }
    if (-not $rconPassword) { Write-Warn "No encontré RConPassword. Kick y ban desde el central fallarán hasta rellenar [rcon] en $ConfigPath (o usa -BattlEyeCfg)." }
    if ($rconPort -eq 0) { $rconPort = 2306; if ($rconPassword) { Write-Warn "Sin RConPort en la config; uso 2306." } }

    # --- 5. Token (se conserva al reinstalar; nunca se imprime) ---
    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
    $token = ""
    if ((Test-Path $TokenPath) -and -not $RotateToken) {
        $token = "$(Get-Content -Raw -Path $TokenPath)".Trim()
        if ($token.Length -ge 32) { Write-Step "Conservo el token existente (usa -RotateToken para cambiarlo)" } else { $token = "" }
    }
    if (-not $token) {
        Write-Step "Generando un token nuevo para el agente"
        Write-Utf8NoBom $TokenPath (New-AgentToken $Exe)
    }
    $token = $null

    # --- 6. panel.toml del agente ---
    Write-Step "Escribiendo $ConfigPath (puerto $Port, mapa $mapKey, mundo $WorldSize m)"
    $toml = @"
# Generado por install-agent.ps1 — se puede editar a mano. Guía: docs/INSTALAR-2.0.md
[role]
mode = "agent"

[server]
bind = "127.0.0.1"
port = $Port
data_dir = $(ConvertTo-TomlString $DataDir)

[dayz]
profile_dir = $(ConvertTo-TomlString $ProfileDir)
players_db = $(ConvertTo-TomlString $PlayersDb)
server_dir = $(ConvertTo-TomlString $DayZDir)
adm_glob = "*.ADM"

[map]
world_size = $WorldSize

[rcon]
host = "127.0.0.1"
port = $rconPort
password = $(ConvertTo-TomlString $rconPassword)

[agent]
id = $(ConvertTo-TomlString $AgentId)
server_id = $(ConvertTo-TomlString $ServerId)
central_url = $(ConvertTo-TomlString $CentralUrl)
token_file = "agent.token"
publish_seconds = 5
"@
    Write-Utf8NoBom $ConfigPath $toml
    if (-not $NoTask) { Set-PrivateAcl $InstallDir }

    $Config = Read-PanelConfig $Exe $ConfigPath
    if (-not $Config) { Stop-Install "panel.toml no valida (ver mensaje arriba)." }
} elseif ($RotateToken) {
    Write-Step "Token nuevo en $($Config.token_file)"
    Write-Utf8NoBom $Config.token_file $newToken
}
$newToken = $null

# --- 7. Tarea programada (arranca con Windows, como SYSTEM, se reinicia si cae) ---
$DataDir = $Config.data_dir
$logPath = Join-Path $DataDir "agent.log"
if ($Task) {
    Write-Step "Arrancando la tarea '$TaskName' con la cuenta que tenía ($($Task.Principal.UserId))"
    $Task | Start-ScheduledTask
} elseif (-not $NoTask) {
    Write-Step "Registrando la tarea programada '$TaskName'"
    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
    $cmdArgs = '/c ""' + $Exe + '" --config "' + $ConfigPath + '" >> "' + $logPath + '" 2>&1"'
    $action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument $cmdArgs -WorkingDirectory $InstallDir
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId "S-1-5-18" -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings `
        -Description "SimpleGroup Panel 2.0 — agente de $($Config.server_id) ($($Config.url)/healthz)" | Out-Null
    Start-ScheduledTask -TaskName $TaskName
}

if (-not $NoTask) {
    Write-Step "Esperando a que el agente responda"
    $health = $null
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        try { $health = Invoke-RestMethod -Uri "$($Config.url)/healthz" -TimeoutSec 2; break } catch { }
    }
    if (-not $health) { Stop-Install "El agente no responde en $($Config.url)/healthz. Mira $logPath." }
    Start-Sleep -Seconds 6
    try { $health = Invoke-RestMethod -Uri "$($Config.url)/healthz" -TimeoutSec 2 } catch { }
    Write-Host "  /healthz: ok=$($health.ok) last_publish=$($health.last_publish) last_error=$($health.last_error)"
    if ($health.last_error) {
        Write-Warn "El agente aún no publica en el central (normal hasta que el central tenga el bloque de abajo y se reinicie)."
    }
}

# --- 8. Bloque para el central ---
Write-Host ""
Write-Host "Agente instalado en $InstallDir (tarea '$TaskName', puerto $($Config.port), id '$($Config.agent_id)')." -ForegroundColor Green
if (-not $Keep) {
    Write-Host "Pega esto en el panel.toml del CENTRAL y reinícialo:"
    Write-Host ""
    Write-Host "[[servers]]"
    Write-Host "id = $(ConvertTo-TomlString $Config.server_id)"
    Write-Host "name = $(ConvertTo-TomlString $ServerName)"
    Write-Host "map = $(ConvertTo-TomlString $Map)"
} elseif ($RotateToken) {
    Write-Host "El token es nuevo: cambia token_sha256 en el panel.toml del CENTRAL y reinícialo. Queda así:"
} else {
    Write-Host "En el panel.toml del CENTRAL va así. Si ya lo tienes igual, no cambies nada:"
}
Write-Host ""
Write-Host "[[agents]]"
Write-Host "id = $(ConvertTo-TomlString $Config.agent_id)"
Write-Host "token_sha256 = `"$($Config.token_sha256)`""
Write-Host "servers = [$(ConvertTo-TomlString $Config.server_id)]"
if ($Config.token_file) {
    Write-Host ""
    Write-Host "El token está en $($Config.token_file) (solo Administradores y SYSTEM). No lo copies a ningún otro sitio."
}
