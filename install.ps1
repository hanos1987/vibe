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
    [string]$Version = "0.6.1"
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
            # vibe-0.6.1/vibelang/stdlib/std.vibe: the first folder goes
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

# An earlier try that was stopped between its steps, or could not go back, left the version before in here,
# and it may be the only one. It goes back to its place, all of it, so that the two parts belong together
function Restore-Vibe([string]$Prefix, [string]$Setup) {
    foreach ($name in @("vibelang", "bin/vibec.exe")) {
        $kept = Join-Path (Join-Path $Setup "old") (Split-Path -Leaf $name)
        $now = Join-Path $Prefix $name
        if (-not (Test-Path -LiteralPath $kept)) { continue }
        if (Test-Path -LiteralPath $now) {
            Move-Item -LiteralPath $now -Destination (Join-Path $Setup ("half " + [Guid]::NewGuid().ToString("N")))
        }
        Move-Item -LiteralPath $kept -Destination $now
    }
}

# Put the new compiler and library, which are whole and checked, in the place of the old ones. Both are
# renamed, and when one of the steps fails the old ones come back. The old library goes as a whole: a
# file that only it had would still be used
function Switch-Vibe([string]$Prefix, [string]$Setup) {
    $old = Join-Path $Setup "old"
    New-Item -ItemType Directory -Force -Path $old | Out-Null
    $steps = @()
    try {
        foreach ($name in @("vibelang", "bin/vibec.exe")) {
            $now = Join-Path $Prefix $name
            $kept = Join-Path $old (Split-Path -Leaf $name)
            $fresh = Join-Path $Setup $name
            if (-not (Test-Path -LiteralPath $fresh)) { continue }
            if (Test-Path -LiteralPath $now) {
                Move-Item -LiteralPath $now -Destination $kept
                $steps += , @($kept, $now)
            }
            Move-Item -LiteralPath $fresh -Destination $now
            $steps += , @($now, $fresh)
        }
    } catch {
        $why = $_
        for ($k = $steps.Count - 1; $k -ge 0; $k--) { Move-Item -LiteralPath $steps[$k][0] -Destination $steps[$k][1] }
        throw $why
    }
    Move-Item -LiteralPath $old -Destination (Join-Path $Setup "done with")
}

function Install-VibeFiles([string]$Prefix, [string]$From, [string]$Version, [string]$Here) {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"    # the progress bar makes downloads very slow

    $bin = Join-Path $Prefix "bin"
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $exe = Join-Path $bin "vibec.exe"
    # everything new is made ready in here, and goes to its place in the end
    $setup = Join-Path $Prefix ".vibe-setup"
    try {
        Restore-Vibe $Prefix $setup
        if (Test-Path -LiteralPath $setup) { Remove-Item -LiteralPath $setup -Recurse -Force }
    } catch {
        Show-VibeSteps "the files of an earlier try in $setup are in use ($($_.Exception.Message)). Close what uses that folder, and try again"
        return $false
    }
    # the whole folder gets replaced, so it must be VIBE's
    $lib = Join-Path $Prefix "vibelang"
    if ((Test-Path -LiteralPath $lib) -and -not (Test-Path -LiteralPath (Join-Path $lib "stdlib/std.vibe"))) {
        Show-VibeSteps "$lib is there already, and it isn't the library of VIBE. Rename that folder, or choose another place with -Prefix"
        return $false
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $setup "bin") | Out-Null
    $new = Join-Path (Join-Path $setup "bin") "vibec.exe"
    $files = "$VibeRepo/releases/download/v$Version"

    $own = $false      # a vibe folder that this script is in
    if ($Here) { $own = Test-Path -LiteralPath (Join-Path $Here "vibelang/stdlib/std.vibe") }
    $built = ""
    if ($own) { $built = Join-Path (Join-Path $Here "bin") "vibec.exe" }

    if ((-not $From) -and $own -and (Test-Path -LiteralPath $built)) {
        Write-Host "using $built"
        if ($built -ne $exe) { Copy-Item -LiteralPath $built -Destination $new -Force }
    } else {
        try {
            if ($From) {
                Write-Host "using the release files in $From"
                Copy-Item -LiteralPath (Join-Path $From "vibec-windows-x64.exe") -Destination $new -Force
                $sums = Get-Content -Raw -LiteralPath (Join-Path $From "SHA256SUMS.txt")
            } else {
                Write-Host "getting vibec.exe $Version from $VibeRepo"
                [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
                $list = Join-Path $setup "SHA256SUMS.txt"
                Invoke-WebRequest -UseBasicParsing "$files/SHA256SUMS.txt" -OutFile $list
                Invoke-WebRequest -UseBasicParsing "$files/vibec-windows-x64.exe" -OutFile $new
                $sums = Get-Content -Raw -LiteralPath $list
            }
        } catch {
            Show-VibeSteps "the files of version $Version could not be had ($($_.Exception.Message))"
            return $false
        }
        $want = ""
        foreach ($line in ($sums -split "\r?\n")) {
            if ($line -match '^([0-9a-fA-F]{64}) [ *]vibec-windows-x64\.exe$') { $want = $Matches[1] }
        }
        $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $new).Hash
        if ((-not $want) -or ($got -ne $want)) {
            Show-VibeSteps "the checksum of vibec-windows-x64.exe is wrong, so it was thrown away"
            return $false
        }
        Write-Host "the checksum is right"
    }

    try {
        if ($own) {
            if ($Here -ne $Prefix) {
                foreach ($f in @("vibelang", "examples", "SPEC.md", "README.md", "LICENSE")) {
                    Copy-Item -LiteralPath (Join-Path $Here $f) -Destination $setup -Recurse
                }
            }
        } else {
            $zip = Join-Path $setup "source.zip"
            if ($From) {
                Copy-Item -LiteralPath (Join-Path $From "source.zip") -Destination $zip
            } else {
                Invoke-WebRequest -UseBasicParsing "$VibeRepo/archive/refs/tags/v$Version.zip" -OutFile $zip
            }
            Expand-VibeSource $zip $setup
        }
        if ((-not $own) -or ($Here -ne $Prefix)) {
            $lib = Join-Path (Join-Path $setup "vibelang") "stdlib"
            $its = (Get-Content -Raw -LiteralPath (Join-Path $lib "VERSION")).Trim()
            if ($its -ne $Version) { throw "it is version $its" }
            if (-not (Test-Path -LiteralPath (Join-Path $lib "std.vibe"))) { throw "it is not whole" }
        }
    } catch {
        Show-VibeSteps "the standard library of version $Version could not be had ($($_.Exception.Message))"
        return $false
    }
    try {
        Switch-Vibe $Prefix $setup
    } catch {
        Show-VibeSteps "the new files could not be put into $Prefix ($($_.Exception.Message)). Close what uses that folder, and try again"
        return $false
    }
    # VIBE works without these
    try {
        foreach ($f in @("SPEC.md", "README.md", "LICENSE")) {
            $made = Join-Path $setup $f
            if (Test-Path -LiteralPath $made) { Copy-Item -LiteralPath $made -Destination (Join-Path $Prefix $f) -Force }
        }
        $made = Join-Path $setup "examples"
        if (Test-Path -LiteralPath $made) { Copy-Item -LiteralPath $made -Destination $Prefix -Recurse -Force }
    } catch {
        Write-Host "The texts and examples in $Prefix may be those of the version before ($($_.Exception.Message))"
    }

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

# the side folder goes at the end, whatever happened
function Install-Vibe([string]$Prefix, [string]$From, [string]$Version, [string]$Here) {
    if (-not $Prefix) {
        if (-not $env:LOCALAPPDATA) { Show-VibeSteps "there is no LOCALAPPDATA folder; name one with -Prefix"; return $false }
        $Prefix = Join-Path (Join-Path $env:LOCALAPPDATA "Programs") "vibe"
    }
    $Prefix = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
    if ($Prefix.Length -gt 3) { $Prefix = $Prefix.TrimEnd("\", "/") }    # C:\ itself keeps it
    try {
        return Install-VibeFiles $Prefix $From $Version $Here
    } finally {
        $setup = Join-Path $Prefix ".vibe-setup"
        $old = Join-Path $setup "old"
        if ((Test-Path -LiteralPath $old) -and (Get-ChildItem -LiteralPath $old)) {
            Write-Host "Your files of the version before are in $old"
        } elseif (Test-Path -LiteralPath $setup) {
            Remove-Item -LiteralPath $setup -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

$done = Install-Vibe $Prefix $From $Version $PSScriptRoot
# run through iex there is no file, and exit would close the window
if ((-not $done) -and $PSCommandPath) { exit 1 }
