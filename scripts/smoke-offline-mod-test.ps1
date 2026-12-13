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
    # $ExpectedSummary is a regular expression for the summary line, so adding a case to a
    # sample does not break this check: it is about the package finding its own files.
    param([string]$Name, [int]$ExpectedExit, [string]$ExpectedSummary)

    $output = (& $runner (Join-Path $samples $Name) 2>&1 | Out-String)
    $exit = $LASTEXITCODE
    Write-Output $output
    if ($exit -ne $ExpectedExit) {
        throw "vise-mod-test on '$Name' exited with $exit, expected $ExpectedExit"
    }
    if ($output -notmatch $ExpectedSummary) {
        throw "vise-mod-test on '$Name' did not report a summary matching: $ExpectedSummary"
    }
}

try {
    Invoke-Sample -Name 'passing' -ExpectedExit 0 -ExpectedSummary '(?m)^[1-9]\d* passed, 0 failed \(1 file\)'
    Invoke-Sample -Name 'failing' -ExpectedExit 1 -ExpectedSummary '(?m)^\d+ passed, [1-9]\d* failed \(1 file\)'
} finally {
    Remove-Item -LiteralPath $extraction -Recurse -Force -ErrorAction SilentlyContinue
}

# The failing sample's exit code must not become this step's.
$global:LASTEXITCODE = 0
Write-Output 'Packaged vise-mod-test ran the sample mods.'
