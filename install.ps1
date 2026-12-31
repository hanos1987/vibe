<#
.SYNOPSIS
  Installs VIBE on Windows: the native compiler vibec.exe and its standard library.

.DESCRIPTION
  Run from a downloaded vibe folder, it takes the standard library from there, and bin\vibec.exe
  too if you have put it there. Otherwise it gets both from this version's release on GitHub, and
  checks vibec.exe against the checksum of the release.

  Everything goes into one folder, %LOCALAPPDATA%\Programs\vibe unless you name another. It needs
  no administrator rights and changes no settings; it prints how to put vibec on your PATH.

.PARAMETER Prefix
  The folder to install into.

.PARAMETER From
  A folder that already holds the files of the release: vibec-windows-x64.exe and SHA256SUMS.txt,
  and its source code as source.zip when this script is not in a vibe folder.

.EXAMPLE
  powershell -ExecutionPolicy RemoteSigned -File install.ps1

.EXAMPLE
  irm https://raw.githubusercontent.com/hanos1987/vibe/master/install.ps1 | iex
#>

param(
    [string]$Prefix = "",
    [string]$From = "",
    [string]$Version = "0.6.0"
)

$VibeRepo = "https://github.com/hanos1987/vibe"

function Show-VibeSteps([string]$Why) {
    Write-Host ""
    Write-Host "VIBE is not installed: $Why"
    Write-Host ""
    Write-Host "To set it up by hand:"
    Write-Host "  1. Open $VibeRepo/releases"
    Write-Host "  2. Follow the Windows steps of the newest version that has vibec-windows-x64.exe."
    Write-Host ""
    Write-Host "Or use VIBE in Ubuntu on Windows (WSL):"
    Write-Host "  1. In PowerShell as administrator:  wsl --install -d Ubuntu"
    Write-Host "  2. Restart the computer, open Ubuntu from the Start menu, and type there:"
    Write-Host "       git clone $VibeRepo"
    Write-Host "       cd vibe"
    Write-Host "       ./install.sh"
}

# The library and the texts out of the source zip of the release, into $Dest
function Expand-VibeSource([string]$Zip, [string]$Dest) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        foreach ($entry in $archive.Entries) {
            # vibe-0.6.0/vibelang/stdlib/std.vibe: the first folder goes
            $name = $entry.FullName -replace '^[^/]+/', ''
            if ($name -notmatch '^(vibelang/|examples/|SPEC\.md$|README\.md$|LICENSE$)') { continue }
            if ($name.EndsWith("/") -or $name -match '(^|/)\.\.(/|$)|[\\:]') { continue }
            $to = Join-Path $Dest $name
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $to, $true)
        }
    } finally {
        $archive.Dispose()
    }
}

function Install-Vibe([string]$Prefix, [string]$From, [string]$Version, [string]$Here) {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"    # the progress bar makes downloads very slow

    if (-not $Prefix) {
        if (-not $env:LOCALAPPDATA) { Show-VibeSteps "there is no LOCALAPPDATA folder; name one with -Prefix"; return $false }
        $Prefix = Join-Path (Join-Path $env:LOCALAPPDATA "Programs") "vibe"
    }
    $Prefix = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
    $bin = Join-Path $Prefix "bin"
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $exe = Join-Path $bin "vibec.exe"
    $new = Join-Path $bin "vibec.download"
    $files = "$VibeRepo/releases/download/v$Version"

    $own = $false      # a vibe folder that this script is in
    if ($Here) { $own = Test-Path (Join-Path $Here "vibelang/stdlib/std.vibe") }
    $built = ""
    if ($own) { $built = Join-Path (Join-Path $Here "bin") "vibec.exe" }

    if ((-not $From) -and $own -and (Test-Path $built)) {
        Write-Host "using $built"
        if ($built -ne $exe) { Copy-Item -Force $built $new }
    } else {
        try {
            if ($From) {
                Write-Host "using the release files in $From"
                Copy-Item -Force (Join-Path $From "vibec-windows-x64.exe") $new
                $sums = Get-Content -Raw (Join-Path $From "SHA256SUMS.txt")
            } else {
                Write-Host "getting vibec.exe $Version from $VibeRepo"
                [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
                $list = Join-Path $bin "SHA256SUMS.txt"
                Invoke-WebRequest -UseBasicParsing "$files/SHA256SUMS.txt" -OutFile $list
                Invoke-WebRequest -UseBasicParsing "$files/vibec-windows-x64.exe" -OutFile $new
                $sums = Get-Content -Raw $list
            }
        } catch {
            Show-VibeSteps "the files of version $Version could not be had ($($_.Exception.Message))"
            return $false
        }
        $want = ""
        foreach ($line in ($sums -split "\r?\n")) {
            if ($line -match '^([0-9a-fA-F]{64}) [ *]vibec-windows-x64\.exe$') { $want = $Matches[1] }
        }
        $got = (Get-FileHash -Algorithm SHA256 $new).Hash
        if ((-not $want) -or ($got -ne $want)) {
            Remove-Item $new
            Show-VibeSteps "the checksum of vibec-windows-x64.exe is wrong, so it was thrown away"
            return $false
        }
        Write-Host "the checksum is right"
    }

    if ($own) {
        if ($Here -ne $Prefix) {
            $lib = Join-Path $Prefix "vibelang"
            New-Item -ItemType Directory -Force -Path $lib | Out-Null
            Copy-Item -Recurse -Force (Join-Path (Join-Path $Here "vibelang") "*") $lib
            $samples = Join-Path $Prefix "examples"
            New-Item -ItemType Directory -Force -Path $samples | Out-Null
            Copy-Item -Recurse -Force (Join-Path (Join-Path $Here "examples") "*") $samples
            foreach ($f in @("SPEC.md", "README.md", "LICENSE")) { Copy-Item -Force (Join-Path $Here $f) $Prefix }
        }
    } else {
        try {
            $zip = Join-Path $bin "source.zip"
            if ($From) {
                Copy-Item -Force (Join-Path $From "source.zip") $zip
            } else {
                Invoke-WebRequest -UseBasicParsing "$VibeRepo/archive/refs/tags/v$Version.zip" -OutFile $zip
            }
            Expand-VibeSource $zip $Prefix
            Remove-Item $zip
        } catch {
            Show-VibeSteps "the standard library of version $Version could not be had ($($_.Exception.Message))"
            return $false
        }
    }
    if (Test-Path $new) { Move-Item -Force $new $exe }

    # Smart App Control stops a program at its start, and that is an error here
    $says = ""
    try { $says = (& $exe --version | Out-String).Trim() } catch { $says = $_.Exception.Message }
    if ($says -ne "vibec $Version") {
        Show-VibeSteps "$exe does not run as version $Version. It said: $says"
        Write-Host ""
        Write-Host "If Windows says that Smart App Control blocked it, leave that on and use WSL as above."
        return $false
    }

    Write-Host ""
    Write-Host "installed $says in $Prefix"
    Write-Host "  compiler:            $exe"
    Write-Host "  language reference:  $(Join-Path $Prefix 'SPEC.md')"
    Write-Host "  examples:            $(Join-Path $Prefix 'examples')"
    $user = [string][Environment]::GetEnvironmentVariable("Path", "User")
    if (($user -split ";") -notcontains $bin) {
        Write-Host ""
        Write-Host "To use vibec from any folder, type this once in PowerShell, then open a new window:"
        Write-Host "  [Environment]::SetEnvironmentVariable('Path', [Environment]::GetEnvironmentVariable('Path', 'User') + ';$bin', 'User')"
    }
    Write-Host ""
    Write-Host "Try it:"
    Write-Host "  & `"$exe`" `"$(Join-Path (Join-Path $Prefix 'examples') 'wc.vibe')`" -o wc.exe"
    Write-Host "  .\wc.exe `"$(Join-Path $Prefix 'README.md')`"    (counts lines, words and bytes)"
    return $true
}

$done = Install-Vibe $Prefix $From $Version $PSScriptRoot
# run through iex there is no file, and exit would close the window
if ((-not $done) -and $PSCommandPath) { exit 1 }
