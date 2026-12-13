param(
    [Parameter(Mandatory = $true)][string]$Archive,
    [Parameter(Mandatory = $true)][string]$ExtractionParent
)

# Runs the packaged vise-mod-test on the sample mods with no extra options, so it has to find
# the Luau plugin, scripts/lib and the natives map inside the package by itself.

$ErrorActionPreference = 'Stop'

$archiveFile = Get-Item -LiteralPath $Archive
$parent = Get-Item -LiteralPath $ExtractionParent
$nonce = [Guid]::NewGuid().ToString('N').Substring(0, 8)
$extraction = Join-Path $parent.FullName "Extracted VISE mod test $nonce"
if (Test-Path -LiteralPath $extraction) {
    throw 'Expected a fresh mod test workspace'
}
Expand-Archive -LiteralPath $archiveFile.FullName -DestinationPath $extraction
$package = Join-Path $extraction $archiveFile.BaseName
$runner = Join-Path $package 'bin/vise-mod-test.exe'
$samples = Join-Path (Split-Path -Parent $PSScriptRoot) 'hosts/mod-test/samples'

function Invoke-Sample {
    param([string]$Name, [int]$ExpectedExit, [string]$ExpectedText)

    $output = (& $runner (Join-Path $samples $Name) 2>&1 | Out-String)
    $exit = $LASTEXITCODE
    Write-Output $output
    if ($exit -ne $ExpectedExit) {
        throw "vise-mod-test on '$Name' exited with $exit, expected $ExpectedExit"
    }
    if (-not $output.Contains($ExpectedText)) {
        throw "vise-mod-test on '$Name' did not report: $ExpectedText"
    }
}

try {
    Invoke-Sample -Name 'passing' -ExpectedExit 0 -ExpectedText '3 passed, 0 failed (1 file)'
    Invoke-Sample -Name 'failing' -ExpectedExit 1 -ExpectedText '2 passed, 3 failed (1 file)'
} finally {
    Remove-Item -LiteralPath $extraction -Recurse -Force -ErrorAction SilentlyContinue
}

# The failing sample's exit code must not become this step's.
$global:LASTEXITCODE = 0
Write-Output 'Packaged vise-mod-test ran the sample mods.'
