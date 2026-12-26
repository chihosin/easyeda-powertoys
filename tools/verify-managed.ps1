# Run in a new PowerShell process with a trusted local release directory.
param([Parameter(Mandatory=$true)][string]$FromDir)

$ErrorActionPreference = 'Stop'
$dist = (Get-Item -LiteralPath $FromDir).FullName
$files = @{}
foreach ($line in (Get-Content -LiteralPath (Join-Path $dist 'SHA256SUMS'))) {
    if ($line -cnotmatch '^([a-f0-9]{64})  ([a-zA-Z0-9_.-]+)$') { throw 'Invalid checksum manifest' }
    $file = $Matches[2]
    if ($files.ContainsKey($file) -or (Get-FileHash -LiteralPath (Join-Path $dist $file)).Hash -ne $Matches[1]) {
        throw "Bad digest for $file"
    }
    $files[$file] = $true
}
if (!$files.ContainsKey('install.ps1')) { throw 'Missing Windows installer checksum' }

$profileDir = Join-Path ([IO.Path]::GetTempPath()) ("EPT " + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $profileDir | Out-Null
$prior = $env:USERPROFILE
$priorPath = $env:Path
try {
    $env:USERPROFILE = $profileDir
    $root = Join-Path $profileDir '.local\share\easyeda-powertoys\managed'
    $skill = Join-Path $profileDir '.agents\skills\easyeda-powertoys'
    if ($env:EPT_TEST_MAIN_SHA) {
        & (Join-Path $dist 'install.ps1') -Channel main
        $fresh = & (Join-Path $root 'current/commands/easyeda-powertoys.exe') status | ConvertFrom-Json
        if ($LASTEXITCODE -or $fresh.commit -ne $env:EPT_TEST_MAIN_SHA) { throw 'Unexpected fresh Main build' }
        & (Join-Path $dist 'install.ps1') -Version '0.5.3'
        & (Join-Path $root 'current/commands/easyeda-powertoys.exe') upgrade --from-dir $dist
        if ($LASTEXITCODE) { throw 'Upgrade from 0.5.3 failed' }
    } else {
        & (Join-Path $dist 'install.ps1') -FromDir $dist
    }
    $exe = (Get-Command easyeda-powertoys -CommandType Application).Source
    if (!$exe.StartsWith("$root\")) { throw 'Unexpected command location' }
    $doctor = & $exe doctor --install | ConvertFrom-Json
    if ($LASTEXITCODE -or !$doctor.managed -or $doctor.problems) { throw 'Managed doctor failed' }
    & $exe python -c 'import easyeda_powertoys, easyeda_cruncher, easyeda_kitherm, easyeda_openems, gmsh'
    if ($LASTEXITCODE) { throw 'Python imports failed' }
    & $exe skill install
    if ($LASTEXITCODE -or !(Test-Path -LiteralPath "$skill\SKILL.md")) { throw 'Missing Skill' }
    & $exe upgrade --from-dir $dist
    if ($LASTEXITCODE) { throw 'Candidate reinstallation failed' }
    $state = & $exe skill status | ConvertFrom-Json
    if ($LASTEXITCODE -or $state.status -ne 'linked') { throw 'Lost Skill' }
    $draft = & $exe feedback missing | ConvertFrom-Json
    if ($LASTEXITCODE -or $draft.status -ne 'local_draft') { throw 'Missing local draft' }
    $env:EPT_TEST_HOME = $profileDir
    & $exe python -IB (Join-Path $PSScriptRoot 'verify_channels.py') $dist
    if ($LASTEXITCODE) { throw 'Channel checks failed' }
    # Ensure cleanup detaches even nested junctions without deleting their targets.
    $outside = Join-Path $profileDir 'external'
    New-Item -ItemType Directory -Path $outside | Out-Null
    New-Item -ItemType File -Path "$outside\keep" | Out-Null
    New-Item -ItemType Junction -Path "$root\versions\external" -Target $outside | Out-Null
    & $exe uninstall --yes
    if ($LASTEXITCODE) { throw 'Uninstall failed' }
    for ($i = 0; $i -lt 120 -and (Get-ChildItem -Force -LiteralPath (Split-Path $root)); $i++) {
        Start-Sleep -Milliseconds 250
    }
    if ((Get-ChildItem -Force -LiteralPath (Split-Path $root)) -or (Get-Item -LiteralPath $skill -ErrorAction SilentlyContinue)) {
        throw 'Incomplete removal'
    }
    if (!(Test-Path -LiteralPath "$outside\keep")) { throw 'External file removed' }
} finally {
    $env:USERPROFILE = $prior
    $env:Path = $priorPath
    [IO.Directory]::Delete($profileDir, $true)
}
