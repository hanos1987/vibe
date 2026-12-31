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

# A name in the side folder that nothing there has yet
function New-VibeName([string]$Setup, [string]$What) {
    return Join-Path $Setup ($What + " " + [Guid]::NewGuid().ToString("N").Substring(0, 8))
}

# Rename a file or a folder, as a whole or not at all. Move-Item doesn't do for that: it copies and deletes a
# folder that can't be renamed, and leaves it in pieces when a file in it is in use. A virus scanner holds
# a new file for a moment, so this tries for about four seconds
function Move-Vibe([string]$From, [string]$To) {
    for ($k = 1; ; $k++) {
        try {
            if ([IO.Directory]::Exists($From)) { [IO.Directory]::Move($From, $To) } else { [IO.File]::Move($From, $To) }
            return
        } catch {
            if ($k -ge 15) { throw "$From can't be moved: $($_.Exception.GetBaseException().Message)" }
            Start-Sleep -Milliseconds 300
        }
    }
}

# Put right what an earlier try left. The side folder's "old" holds the version before while the new one goes to its
# place. The file "switched" says that this was done, and "old" only waits to be removed. Without that file
# the version before goes back, all of it, so that the two parts belong together. Every step is one
# rename: wherever this stops, the next try goes on from there
function Restore-Vibe([string]$Prefix, [string]$Setup) {
    $switched = Join-Path $Setup "switched"
    $done = Test-Path -LiteralPath $switched
    foreach ($name in @("vibelang", "bin/vibec.exe")) {
        $kept = Join-Path (Join-Path $Setup "old") (Split-Path -Leaf $name)
        if (-not (Test-Path -LiteralPath $kept)) { continue }
        if ($done) {
            Move-Vibe $kept (New-VibeName $Setup "gone")
            continue
        }
        $now = Join-Path $Prefix $name
        if (Test-Path -LiteralPath $now) { Move-Vibe $now (New-VibeName $Setup "half") }
        Move-Vibe $kept $now
    }
    if ($done) { [IO.File]::Delete($switched) }
}

# Put the new compiler and library in $New, which are whole and checked, in the place of the old ones. When a step
# fails, the old ones come back. The old library goes as a whole: a file that only it had would still be used
function Switch-Vibe([string]$Prefix, [string]$Setup, [string]$New) {
    $old = Join-Path $Setup "old"
    New-Item -ItemType Directory -Force -Path $old | Out-Null
    try {
        foreach ($name in @("vibelang", "bin/vibec.exe")) {
            $now = Join-Path $Prefix $name
            $fresh = Join-Path $New $name
            if (-not (Test-Path -LiteralPath $fresh)) { continue }
            if (Test-Path -LiteralPath $now) { Move-Vibe $now (Join-Path $old (Split-Path -Leaf $name)) }
            Move-Vibe $fresh $now
        }
        [IO.File]::WriteAllText((Join-Path $Setup "switched"), "")
    } catch {
        $why = $_
        Restore-Vibe $Prefix $Setup
        throw $why
    }
}

# Does the side folder hold parts of the version before that have no other copy?
function Test-VibeOld([string]$Setup) {
    $old = Join-Path $Setup "old"
    if (Test-Path -LiteralPath (Join-Path $Setup "switched")) { return $false }
    return [bool]((Test-Path -LiteralPath $old) -and (Get-ChildItem -LiteralPath $old -Force))
}

# Remove the side folder, but never the only copy of something. A program that still runs can't be removed:
# it stays, does no harm, and the next try removes it. Of a link to a folder only the link goes
function Clear-Vibe([string]$Setup) {
    $old = Join-Path $Setup "old"
    $switched = Join-Path $Setup "switched"
    for ($k = 1; $k -le 3; $k++) {
        if (-not (Test-Path -LiteralPath $Setup)) { return }
        if (Test-VibeOld $Setup) { return }
        if ($k -gt 1) { Start-Sleep -Milliseconds 300 }
        $all = @(Get-ChildItem -LiteralPath $old -Force -ErrorAction SilentlyContinue)
        $all += @(Get-ChildItem -LiteralPath $Setup -Force -ErrorAction SilentlyContinue)
        foreach ($one in $all) {
            if ($one.Name -eq "switched") { continue }
            if ($one.PSIsContainer -and $one.LinkType) {
                try { [IO.Directory]::Delete($one.FullName) } catch { }
            } else {
                Remove-Item -LiteralPath $one.FullName -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
        # this file goes last: without it, what is in "old" would be brought back
        if (-not (Test-Path -LiteralPath $old)) {
            Remove-Item -LiteralPath $switched -Force -ErrorAction SilentlyContinue
            if (-not (Get-ChildItem -LiteralPath $Setup -Force)) {
                Remove-Item -LiteralPath $Setup -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

# Is the folder $Lib the library of VIBE, so that it may be replaced? A try that was stopped, or an older install.ps1,
# may have left it in pieces, without std.vibe. Then it is VIBE's when it has files of the library in $New, and
# nothing else but Vibe code beside them; or when it is empty
function Test-VibeLibrary([string]$Lib, [string]$New) {
    if (Test-Path -LiteralPath (Join-Path $Lib "stdlib/std.vibe")) { return $true }
    if (-not [IO.Directory]::Exists($Lib)) { return $false }
    # what can't be read, or lies too deep, isn't VIBE's
    try { $files = @([IO.Directory]::GetFiles($Lib, "*", [IO.SearchOption]::AllDirectories)) } catch { return $false }
    $known = 0
    foreach ($file in $files) {
        $name = $file.Substring($Lib.Length + 1)
        if (Test-Path -LiteralPath (Join-Path $New $name)) { $known += 1; continue }
        if ($name -notmatch '^stdlib[\\/].+\.vibe$') { return $false }
    }
    return (($known -gt 0) -or ($files.Count -eq 0))
}

function Install-VibeFiles([string]$Prefix, [string]$From, [string]$Version, [string]$Here) {
    $ErrorActionPreference = "Stop"
    $ProgressPreference = "SilentlyContinue"    # the progress bar makes downloads very slow

    $bin = Join-Path $Prefix "bin"
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    $exe = Join-Path $bin "vibec.exe"
    $setup = Join-Path $Prefix ".vibe-setup"
    try {
        Restore-Vibe $Prefix $setup
    } catch {
        Show-VibeSteps "the files of an earlier try could not be put right ($($_.Exception.Message)). Close what uses $Prefix, and try again"
        return $false
    }
    Clear-Vibe $setup
    # everything new is made ready in here, and goes to its place in the end
    $make = New-VibeName $setup "new"
    New-Item -ItemType Directory -Force -Path (Join-Path $make "bin") | Out-Null
    $new = Join-Path (Join-Path $make "bin") "vibec.exe"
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
                $list = Join-Path $make "SHA256SUMS.txt"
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
                    Copy-Item -LiteralPath (Join-Path $Here $f) -Destination $make -Recurse
                }
            }
        } else {
            $zip = Join-Path $make "source.zip"
            if ($From) {
                Copy-Item -LiteralPath (Join-Path $From "source.zip") -Destination $zip
            } else {
                Invoke-WebRequest -UseBasicParsing "$VibeRepo/archive/refs/tags/v$Version.zip" -OutFile $zip
            }
            Expand-VibeSource $zip $make
        }
        if ((-not $own) -or ($Here -ne $Prefix)) {
            $lib = Join-Path (Join-Path $make "vibelang") "stdlib"
            $its = (Get-Content -Raw -LiteralPath (Join-Path $lib "VERSION")).Trim()
            if ($its -ne $Version) { throw "it is version $its" }
            if (-not (Test-Path -LiteralPath (Join-Path $lib "std.vibe"))) { throw "it is not whole" }
        }
    } catch {
        Show-VibeSteps "the standard library of version $Version could not be had ($($_.Exception.Message))"
        return $false
    }
    # before anything is replaced: does it run here? Smart App Control stops a program at its start, and that is
    # an error here
    $runs = $exe
    if (Test-Path -LiteralPath $new) { $runs = $new }
    $says = ""
    try { $says = (& $runs --version | Out-String).Trim() } catch { $says = $_.Exception.Message }
    if ($says -ne "vibec $Version") {
        Show-VibeSteps "vibec.exe does not run as version $Version. It said: $says"
        Write-Host ""
        Write-Host "If Windows says that Smart App Control blocked it, leave that on and use WSL as above."
        return $false
    }

    # the whole folder gets replaced, so it must be VIBE's
    $lib = Join-Path $Prefix "vibelang"
    $fresh = Join-Path $make "vibelang"
    if ((Test-Path -LiteralPath $fresh) -and (Test-Path -LiteralPath $lib) -and -not (Test-VibeLibrary $lib $fresh)) {
        Show-VibeSteps "$lib is there already, and it isn't the library of VIBE. Rename that folder, or choose another place with -Prefix"
        return $false
    }
    try {
        Switch-Vibe $Prefix $setup $make
    } catch {
        Show-VibeSteps "the new files could not be put into $Prefix ($($_.Exception.Message)). Close what uses that folder, and try again"
        return $false
    }
    # VIBE works without these
    try {
        foreach ($f in @("SPEC.md", "README.md", "LICENSE")) {
            $made = Join-Path $make $f
            if (Test-Path -LiteralPath $made) { Copy-Item -LiteralPath $made -Destination (Join-Path $Prefix $f) -Force }
        }
        $made = Join-Path $make "examples"
        if (Test-Path -LiteralPath $made) { Copy-Item -LiteralPath $made -Destination $Prefix -Recurse -Force }
    } catch {
        Write-Host "The texts and examples in $Prefix may be those of the version before ($($_.Exception.Message))"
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
        Clear-Vibe $setup
        if (Test-VibeOld $setup) {
            Write-Host ""
            Write-Host "The version before is not whole in $Prefix now. The missing part of it is in $(Join-Path $setup 'old')"
            Write-Host "Close what uses these folders, then run install.ps1 again: before anything else it puts that part back."
            Write-Host "Or set VIBE up by hand there, but then remove the folder $setup first."
        }
    }
}

$done = Install-Vibe $Prefix $From $Version $PSScriptRoot
# run through iex there is no file, and exit would close the window
if ((-not $done) -and $PSCommandPath) { exit 1 }
