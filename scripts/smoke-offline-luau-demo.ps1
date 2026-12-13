param(
    [Parameter(Mandatory = $true)][string]$Archive,
    [Parameter(Mandatory = $true)][string]$ExtractionParent,
    [switch]$VerifyStaticRuntime
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'windows-offline-tools.ps1')

function Confirm-StaticRuntime {
    param([string[]]$Binaries)

    $dumpbin = Get-ViseDumpbin

    foreach ($binary in $Binaries) {
        $report = & $dumpbin /dependents $binary
        if ($LASTEXITCODE -ne 0) {
            throw "Could not inspect dependencies for $binary"
        }
        $dlls = @($report | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^[\w.-]+[.]dll$' })
        if ($dlls.Count -lt 1) {
            throw "No imported DLLs found for $binary"
        }
        $dynamicRuntime = $dlls | Where-Object {
            $_ -match '^(MSVCP|MSVCR|VCRUNTIME|CONCRT|VCCORLIB|UCRTBASE|api-ms-win-crt)'
        }
        if ($dynamicRuntime) {
            throw "Dynamic Visual C++ runtime dependency in $binary (${dynamicRuntime})"
        }
        Write-Output "Verified runtime imports for $(Split-Path -Leaf $binary): $($dlls -join ', ')"
    }
}
$archiveFile = Get-Item -LiteralPath $Archive
$parent = Get-Item -LiteralPath $ExtractionParent
$nonce = [Guid]::NewGuid().ToString('N').Substring(0, 8)
$extraction = Join-Path $parent.FullName "Extracted VISE demo $nonce"
if (Test-Path -LiteralPath $extraction) {
    throw 'Expected a fresh extraction directory'
}
Expand-Archive -LiteralPath $archiveFile.FullName -DestinationPath $extraction
$package = Join-Path $extraction $archiveFile.BaseName
$demo = Join-Path $package 'bin/vise-offline-demo.exe'
if ($VerifyStaticRuntime) {
    $plugin = Join-Path $package 'bin/vise-luau.asi'
    $sdkHost = Join-Path $package 'bin/vise-sdk-host.exe'
    $modTest = Join-Path $package 'bin/vise-mod-test.exe'
    Confirm-StaticRuntime -Binaries $demo, $plugin, $sdkHost, $modTest
}

Push-Location -LiteralPath $parent.FullName
try {
    $output = @('edit', 'break', 'reset', 'quit') | & $demo
    $demoExit = $LASTEXITCODE
} finally {
    Pop-Location
}
$output
if ($demoExit -ne 0) {
    throw "Extracted demo exited with $demoExit"
}

$sequence = @(
    'Original script loaded'
    'Original script tick 1'
    'Edited script loaded'
    'Edited script tick 1'
    'Luau reload rejected'
    'Edited script tick 3'
    'Original script loaded'
    'Original script tick 1'
    'Demo stopped.'
)
$pattern = '(?s)' + (($sequence | ForEach-Object { [regex]::Escape($_) }) -join '.*?')
if (($output -join "`n") -cnotmatch $pattern) {
    throw 'Extracted demo did not show the expected last-good reload sequence'
}
Write-Output "Fresh extraction and demo verified: $extraction"
