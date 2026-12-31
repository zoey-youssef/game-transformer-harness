<#
.SYNOPSIS
Installs the TV player (gth-tv) for the current user, or updates it (docs/tv.md, "Installing").

.DESCRIPTION
Downloads the newest release and the emulator cores it pins, checks every file's SHA-256, and
puts an icon on the desktop. The program and the cores go to -Root, the recordings and the
other data to -Data. It asks for the player's name and the recordings' licence the first time.
It never touches recordings, ROMs or settings that are there already.

Plain ASCII on purpose: Windows PowerShell 5.1 reads a script without a byte order mark in the
system's old code page.
#>
[CmdletBinding()]
param(
    # A version to install instead of the newest release.
    [string]$Version = '',
    # A package on this computer instead of a release.
    [string]$Package = '',
    # The program, the cores and the settings. Only this user should be able to write here.
    [string]$Root = (Join-Path $env:LOCALAPPDATA 'gth-tv'),
    # Recordings, ROMs, BIOS files and practice states.
    [string]$Data = 'D:\gth-tv',
    # The recordings' player and SPDX licence, asked for when they're needed and not given.
    [string]$Player = '',
    [string]$License = '',
    # Another account of this computer that may read and write -Data.
    [string]$ShareWith = '',
    # A directory with one directory per long job running on this computer: the player warns.
    [string]$Jobs = '',
    [switch]$NoShortcuts,
    # For the player's own "Update": waits until it has quit, and starts it again at the end,
    # also if the update failed.
    [switch]$Restart
)

Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'
# Windows PowerShell draws its progress bar so often that downloads take many times as long.
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = 'zoey-youssef/game-transformer-harness'

function Get-Checked([string]$Url, [string]$Path, [string]$Sha256) {
    if ((Test-Path -LiteralPath $Path) -and
        (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Sha256) {
        return
    }
    $partial = "$Path.partial"
    Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $partial
    $hash = (Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash
    if ($hash -ne $Sha256) {
        Remove-Item -LiteralPath $partial
        throw "$Url has the SHA-256 $hash, not $Sha256"
    }
    Move-Item -LiteralPath $partial -Destination $Path -Force
}

# Removes a directory of ours: one that holds the program, or a half-unpacked one.
function Remove-Program([string]$Name) {
    $path = Join-Path $Root $Name
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}

# Renames a directory of ours. A virus scanner may hold a file in it, for a moment.
function Rename-Part([string]$From, [string]$To) {
    for ($try = 1; ; $try++) {
        try {
            Rename-Item -LiteralPath (Join-Path $Root $From) -NewName $To
            return
        } catch {
            if ($try -ge 10) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
}

function Assert-Quit {
    if (Get-Process -Name 'gth-tv' -ErrorAction SilentlyContinue) {
        throw 'gth-tv is running: quit it first'
    }
}

function New-Directory([string]$Path) {
    New-Item -ItemType Directory -Force -Path $Path | Out-Null
}

# A TOML literal string, which takes backslashes as they are.
function ConvertTo-Toml([string]$Value) {
    if ($Value -match "['\x00-\x1f]") {
        throw "quotes and control characters aren't allowed in: $Value"
    }
    "'$Value'"
}

if (-not $Root -or -not [IO.Path]::IsPathRooted($Root)) {
    throw "-Root must be a full path, not '$Root'"
}
if (-not [IO.Path]::IsPathRooted($Data)) {
    throw "-Data must be a full path, not '$Data'"
}
$app = Join-Path $Root 'app'
$cores = Join-Path $Root 'cores'
$settings = Join-Path $Root 'gth-tv.toml'

function Start-Player {
    Start-Process -FilePath (Join-Path $app 'gth-tv.exe') -WorkingDirectory $Root `
        -ArgumentList '--setup', "`"$settings`""
}

trap {
    if (-not (Test-Path variable:settings)) { break }  # -Root itself is wrong
    if ($Restart) {
        # The player shows it: there's no keyboard to read it with here.
        [IO.File]::WriteAllText((Join-Path $Root 'update-error.txt'), "$_")
        Start-Player
    }
    break
}

if ($Restart) {
    Get-Process -Name 'gth-tv' -ErrorAction SilentlyContinue |
        Wait-Process -Timeout 30 -ErrorAction SilentlyContinue
}
Assert-Quit
New-Directory $Root

# The package.
if (-not $Package) {
    if ($Version) {
        $release = Invoke-RestMethod "https://api.github.com/repos/$Repo/releases/tags/gth-tv-v$Version"
    } else {
        $release = Invoke-RestMethod "https://api.github.com/repos/$Repo/releases?per_page=100" |
            ForEach-Object { $_ } |
            Where-Object { $_.tag_name -like 'gth-tv-v*' -and -not $_.draft } |
            Select-Object -First 1
        if (-not $release) { throw 'there is no release of gth-tv yet' }
    }
    $asset = @($release.assets | Where-Object { $_.name -like 'gth-tv-*-windows.zip' })[0]
    Write-Host "Downloading $($asset.name)"
    $Package = Join-Path $Root 'package.zip'
    Get-Checked $asset.browser_download_url $Package ($asset.digest -replace '^sha256:', '')
}
Remove-Program 'app.new'
Expand-Archive -LiteralPath $Package -DestinationPath (Join-Path $Root 'app.new')

# The cores it pins, taken from the old version where they are the same.
Remove-Program 'cores.new'
New-Directory (Join-Path $Root 'cores.new')
foreach ($line in Get-Content -LiteralPath (Join-Path $Root 'app.new\cores.tsv')) {
    $file, $url, $sha256 = $line -split "`t"
    Write-Host "Core $file"
    $path = Join-Path $Root "cores.new\$file"
    if (Test-Path -LiteralPath (Join-Path $cores $file)) {
        Copy-Item -LiteralPath (Join-Path $cores $file) -Destination $path
    }
    Get-Checked $url $path $sha256
}

# The new version and its cores take the old ones' places together, once they're complete. If one
# can't, such as while a virus scanner reads it, the old ones go back.
Assert-Quit  # the downloads may have taken a while
$parts = 'app', 'cores'
foreach ($part in $parts) { Remove-Program "$part.old" }
try {
    foreach ($part in $parts) {
        if (Test-Path -LiteralPath (Join-Path $Root $part)) {
            Rename-Part $part "$part.old"
        }
        Rename-Part "$part.new" $part
    }
} catch {
    $failure = $_
    foreach ($part in $parts) {
        if (-not (Test-Path -LiteralPath (Join-Path $Root "$part.old"))) { continue }
        # Aside rather than deleted, which could stop halfway: the next update removes it.
        try {
            if (Test-Path -LiteralPath (Join-Path $Root $part)) { Rename-Part $part "$part.new" }
            Rename-Part "$part.old" $part
        } catch {
            Write-Host "The old $part is still in $part.old: $_"
        }
    }
    throw $failure
}
# What can't be removed now goes at the next update.
foreach ($part in $parts) {
    try { Remove-Program "$part.old" } catch { Write-Host "Left for later: $_" }
}

# The data.
foreach ($name in 'recordings', 'practice', 'roms', 'system') {
    New-Directory (Join-Path $Data $name)
}
if ($ShareWith) {
    & icacls.exe $Data /grant "${ShareWith}:(OI)(CI)M" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "cannot share $Data with $ShareWith" }
}

# The settings, once.
if ((Test-Path -LiteralPath $settings) -and ($Player -or $License -or $Jobs)) {
    Write-Warning "-Player, -License and -Jobs change nothing now: edit $settings instead"
}
if (-not (Test-Path -LiteralPath $settings)) {
    if (-not $Player) { $Player = Read-Host 'Name of the player, kept in every recording' }
    if (-not $License) { $License = Read-Host "The recordings' licence (SPDX, such as CC0-1.0)" }
    $lines = @(
        '# The TV player''s settings (docs/tv.md, "Files").'
        "games_dir = 'app/games'"
        "lock = 'app/cores.lock'"
        "cores_dir = 'cores'"
        "data_dir = $(ConvertTo-Toml $Data)"
        "rom_dir = $(ConvertTo-Toml (Join-Path $Data 'roms'))"
        "recordings = $(ConvertTo-Toml (Join-Path $Data 'recordings'))"
        "practice = $(ConvertTo-Toml (Join-Path $Data 'practice'))"
        "player = $(ConvertTo-Toml $Player)"
        "license = $(ConvertTo-Toml $License)"
    )
    if ($Jobs) { $lines += "jobs = $(ConvertTo-Toml $Jobs)" }
    # Not Set-Content, whose UTF-8 starts with a byte order mark in Windows PowerShell.
    [IO.File]::WriteAllText($settings, ($lines -join "`n") + "`n")
}

# The pairing with the Mac holds a secret, so it moves from where it could be copied to into the
# player's own directory.
$pairing = Join-Path $Data 'pairing.json'
if (Test-Path -LiteralPath $pairing) {
    Copy-Item -LiteralPath $pairing -Destination (Join-Path $Root 'pairing.json') -Force
    Remove-Item -LiteralPath $pairing
    Write-Host 'Paired with the server.'
}

if (-not $NoShortcuts) {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($folder in 'Desktop', 'Programs') {
        $path = Join-Path ([Environment]::GetFolderPath($folder)) 'TV player.lnk'
        $shortcut = $shell.CreateShortcut($path)
        $shortcut.TargetPath = Join-Path $app 'gth-tv.exe'
        $shortcut.Arguments = "--setup `"$settings`""
        $shortcut.WorkingDirectory = $Root
        $shortcut.Description = 'Play and record on the TV'
        $shortcut.Save()
    }
}

Write-Host "gth-tv $((Get-Content -LiteralPath (Join-Path $app 'version.txt') -Raw).Trim()) is installed."
Write-Host "ROMs go to $(Join-Path $Data 'roms'), recordings to $(Join-Path $Data 'recordings')."
if ($Restart) { Start-Player }
