# The release builder embeds the Python manager and selects this release.
[CmdletBinding()]
param(
    [string]$FromDir,
    [ValidateSet("stable", "main")][string]$Channel,
    [string]$Version = '__RELEASE__'
)

$explicitVersion = $PSBoundParameters.ContainsKey("Version")
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or
        $env:PROCESSOR_ARCHITEW6432 -or $PSVersionTable.PSVersion -lt [version]'5.1') {
        throw 'Run 64-bit PowerShell 5.1 or later on Windows x64.'
    }
    $root = Join-Path $env:USERPROFILE '.local\share\easyeda-powertoys\managed'
    $marker = Join-Path $root '.powertoys-v1'
    $existing = Get-Item -Force -LiteralPath $root -ErrorAction SilentlyContinue
    if ($existing) {
        if (($existing.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
            !(Test-Path -LiteralPath $marker -PathType Leaf)) {
            throw "Refusing to replace $root"
        }
    } else {
        New-Item -ItemType Directory -Path $root | Out-Null
        New-Item -ItemType File -Path $marker | Out-Null
    }
    $tmp = Join-Path $root ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $saved = @{}
    foreach ($key in 'UV_PYTHON_INSTALL_DIR','UV_CACHE_DIR','UV_NO_CONFIG') {
        $saved[$key] = [Environment]::GetEnvironmentVariable($key)
    }
    try {
        $zip = Join-Path $tmp 'uv.zip'
        $uv = Join-Path $tmp 'uv.exe'
        $url = 'https://github.com/astral-sh/uv/releases/download/0.13.5/uv-x86_64-pc-windows-msvc.zip'
        Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash -ne 'a38b8d1902b7cfbc76b423ba1bb456f623f42064cdc72628b6075b89afd1019a') {
            throw 'uv archive checksum mismatch'
        }
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp
        $env:UV_PYTHON_INSTALL_DIR = Join-Path $root 'python'
        $env:UV_CACHE_DIR = Join-Path $root 'cache'
        $env:UV_NO_CONFIG = '1'
        & $uv python install --no-bin --no-registry 3.12
        if ($LASTEXITCODE) { throw 'Python installation failed' }
        $previousEncoding = [Console]::OutputEncoding
        try {
            [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
            $python = & $uv python find --managed-python --system 3.12
        } finally {
            [Console]::OutputEncoding = $previousEncoding
        }
        if ($LASTEXITCODE) { throw 'Managed Python not found' }
        $manager = Join-Path $tmp 'manager.py'
        $source = @'
__MANAGER__
'@
        [IO.File]::WriteAllText($manager, $source)
        $selection = @('--version', $Version)
        if ($Channel) {
            if ($FromDir -or $explicitVersion) { throw "Choose one installation source" }
            $selection = @('--channel', $Channel)
        }
        if ($FromDir) {
            $selection = @('--from-dir', (Get-Item -LiteralPath $FromDir).FullName)
        }
        & $python -IB $manager $root $uv @selection
        if ($LASTEXITCODE) { throw 'PowerToys installation failed' }
        $commands = Join-Path $root 'current\commands'
        if (($env:Path -split ';') -notcontains $commands) {
            $env:Path = "$commands;$env:Path"
        }
    } finally {
        foreach ($key in $saved.Keys) {
            [Environment]::SetEnvironmentVariable($key, $saved[$key])
        }
        Remove-Item -LiteralPath $tmp -Force -Recurse
    }
}
