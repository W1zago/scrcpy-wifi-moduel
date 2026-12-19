# setup_android_signing.ps1 - one-time: create the fixed signing key for the phone app
# (scrcpy-wifi-tunnel.apk) and give it to GitHub Actions.
#
# Why: Android installs an update only if it is signed with the SAME key as the app
# already on the phone. Without a fixed key every CI build is signed with a new
# random debug key, so the phone app can never be updated in place.
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_android_signing.ps1
#
# What it does:
#   1. creates %USERPROFILE%\.scrcpy-wifi\signing\tunnel-release.jks with a random password
#      (never overwrites an existing key);
#   2. writes android\keystore.properties (git-ignored) so local builds use the key;
#   3. if the GitHub CLI (gh) is logged in, after your confirmation uploads 4 repository
#      secrets: ANDROID_KEYSTORE_BASE64, ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_ALIAS,
#      ANDROID_KEY_PASSWORD.
# BACK UP the .jks file and keystore.properties: if the key is lost, the phone app
# has to be uninstalled and installed again (pairing is lost).
# NOTE: keep this file pure ASCII (Windows PowerShell 5.1 reads it as ANSI).

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $env:USERPROFILE ".scrcpy-wifi\signing"
$jks = Join-Path $dir "tunnel-release.jks"
$propsFile = Join-Path $root "android\keystore.properties"
$alias = "scrcpy-wifi-tunnel"

function Find-Keytool {
    $cands = @()
    if ($env:JAVA_HOME) { $cands += (Join-Path $env:JAVA_HOME "bin\keytool.exe") }
    $cands += "C:\Program Files\Android\Android Studio\jbr\bin\keytool.exe"
    $cands += "C:\Program Files\Android\Android Studio\jre\bin\keytool.exe"
    foreach ($c in $cands) { if (Test-Path $c) { return $c } }
    $cmd = Get-Command keytool -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

function New-Password {
    $chars = [char[]]"ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
}

function Read-Props($path) {
    $h = @{}
    foreach ($line in Get-Content $path) {
        if ($line -match '^\s*([^#=]+?)\s*=\s*(.*)$') { $h[$Matches[1]] = $Matches[2] }
    }
    return $h
}

if (Test-Path $jks) {
    Write-Host "[sign] Key already exists: $jks - keeping it."
    if (-not (Test-Path $propsFile)) {
        Write-Host "[sign] ERROR: android\keystore.properties is missing, but the key exists."
        Write-Host "[sign] Restore keystore.properties from your backup (it holds the password)."
        exit 1
    }
} else {
    $keytool = Find-Keytool
    if (-not $keytool) {
        Write-Host "[sign] ERROR: keytool not found. Install Android Studio or a JDK 17, or set JAVA_HOME."
        exit 1
    }
    New-Item -ItemType Directory -Force $dir | Out-Null
    $pass = New-Password
    & $keytool -genkeypair -v -keystore $jks -storetype PKCS12 -alias $alias `
        -keyalg RSA -keysize 4096 -validity 36500 `
        -storepass $pass -keypass $pass `
        -dname "CN=scrcpy-wifi tunnel, O=scrcpy-wifi-module" | Out-Null
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $jks)) {
        Write-Host "[sign] ERROR: keytool failed."
        exit 1
    }
    $jksProp = $jks -replace '\\', '/'
    @(
        "# Signing key of the phone app. NEVER commit this file. Back it up with the .jks file.",
        "storeFile=$jksProp",
        "storePassword=$pass",
        "keyAlias=$alias",
        "keyPassword=$pass"
    ) | Set-Content -Encoding ascii $propsFile
    Write-Host "[sign] Created key:   $jks"
    Write-Host "[sign] Created props: $propsFile"
}

$props = Read-Props $propsFile
$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) {
    Write-Host "[sign] GitHub CLI (gh) not found - add these repository secrets by hand"
    Write-Host "       (GitHub -> Settings -> Secrets and variables -> Actions):"
    Write-Host "       ANDROID_KEYSTORE_BASE64  = base64 of $jks"
    Write-Host "       ANDROID_KEYSTORE_PASSWORD, ANDROID_KEY_PASSWORD = storePassword from keystore.properties"
    Write-Host "       ANDROID_KEY_ALIAS = $($props['keyAlias'])"
    exit 0
}
& gh auth status *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[sign] gh is not logged in. Run: gh auth login   then run this script again."
    exit 1
}
Push-Location $root
try {
    $repo = (& gh repo view --json nameWithOwner -q .nameWithOwner)
    $ans = Read-Host "[sign] Upload the key as Actions secrets to $repo ? [Y/n]"
    if ($ans -match '^(n|no)$') { Write-Host "[sign] Skipped."; exit 0 }
    $b64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($jks))
    # Values go through stdin, not the command line
    $b64 | & gh secret set ANDROID_KEYSTORE_BASE64 --repo $repo
    $props['storePassword'] | & gh secret set ANDROID_KEYSTORE_PASSWORD --repo $repo
    $props['keyAlias'] | & gh secret set ANDROID_KEY_ALIAS --repo $repo
    $props['keyPassword'] | & gh secret set ANDROID_KEY_PASSWORD --repo $repo
    Write-Host "[sign] Done. Next release (git tag vX.Y.Z; git push origin vX.Y.Z) builds an updatable APK."
    Write-Host "[sign] BACK UP: $jks and $propsFile"
} finally {
    Pop-Location
}
