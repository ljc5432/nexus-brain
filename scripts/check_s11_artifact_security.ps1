$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RuntimeRoot = Join-Path $Root "build\s11\runtime"
$ArtifactRoot = Join-Path $Root "build\s11\artifacts"

if (-not (Test-Path $RuntimeRoot)) {
    throw "Staged runtime does not exist."
}

$ForbiddenNames = @(
    ".env",
    ".env.local",
    ".env.production",
    "nexus-brain.db",
    "runtime.json",
    "credentials.json",
    "secrets.json",
    "id_rsa",
    "id_ed25519"
)

$ForbiddenExtensions = @(
    ".key",
    ".p12",
    ".pfx",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".wal",
    ".shm"
)

$PrivateKeyPattern = @'
-----BEGIN (?:ENCRYPTED |RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----
'@.Trim()

function Test-ReleaseFile {
    param(
        [Parameter(Mandatory = $true)]
        [System.IO.FileInfo]$File
    )

    $Name = $File.Name.ToLowerInvariant()
    $Extension = $File.Extension.ToLowerInvariant()

    if ($ForbiddenNames -contains $Name) {
        return "forbidden sensitive filename"
    }

    if ($ForbiddenExtensions -contains $Extension) {
        return "forbidden sensitive extension"
    }

    # PEM/CRT/CER files may legitimately contain public CA certificates
    # (for example certifi/cacert.pem). Only private-key material is forbidden.
    if ($Extension -in @(".pem", ".crt", ".cer")) {
        try {
            $Text = Get-Content -LiteralPath $File.FullName -Raw -ErrorAction Stop
        }
        catch {
            return "certificate/key material could not be inspected"
        }

        if ($Text -match $PrivateKeyPattern) {
            return "private key material"
        }
    }

    return $null
}

function Find-ReleaseViolations {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    $Violations = @()

    if (-not (Test-Path $Path)) {
        return $Violations
    }

    Get-ChildItem $Path -Recurse -Force -File | ForEach-Object {
        $Reason = Test-ReleaseFile -File $_
        if ($null -ne $Reason) {
            $Violations += [pscustomobject]@{
                Path = $_.FullName
                Reason = $Reason
            }
        }
    }

    return $Violations
}

Write-Host "==> Scan staged runtime for forbidden user/secrets material" -ForegroundColor Cyan
$Violations = @(Find-ReleaseViolations -Path $RuntimeRoot)

if (Test-Path $ArtifactRoot) {
    Write-Host "==> Scan release artifacts for forbidden user/secrets material" -ForegroundColor Cyan
    $Violations += @(Find-ReleaseViolations -Path $ArtifactRoot)
}

if ($Violations.Count -gt 0) {
    $Lines = @(
        $Violations | ForEach-Object {
            " - $($_.Path) [$($_.Reason)]"
        }
    )
    throw "Forbidden user/secret material entered release output:`n$($Lines -join "`n")"
}

Write-Host "S11 ARTIFACT SECURITY PASS" -ForegroundColor Green
