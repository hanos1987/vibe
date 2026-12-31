# Tests install.ps1 with the PowerShell that runs this file:
#
#   powershell -ExecutionPolicy RemoteSigned -File tests\install_windows.ps1 -Vibec bin\vibec.exe
#
# It installs into new folders below -Work and changes nothing else. "No such release" needs the internet.
param([string]$Vibec = "bin/vibec.exe", [string]$Work = "")

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "install.ps1"
$shell = (Get-Process -Id $PID).Path
$Vibec = (Resolve-Path $Vibec).Path
if (-not $Work) { $Work = Join-Path ([IO.Path]::GetTempPath()) ("vibe install " + [Guid]::NewGuid().ToString("N").Substring(0, 8)) }
New-Item -ItemType Directory -Force -Path $Work | Out-Null
$script:bad = 0

function Check([string]$what, [bool]$good, [string]$more = "") {
    if ($good) { Write-Host "ok   $what" } else { Write-Host "FAIL $what"; if ($more) { Write-Host $more }; $script:bad += 1 }
}

function Run([string]$file, [string[]]$more) {
    $all = @("-NoProfile")
    if ($env:OS -eq "Windows_NT") { $all += @("-ExecutionPolicy", "RemoteSigned") }
    $text = & $shell @all -File $file @more | Out-String
    return @{ code = $LASTEXITCODE; text = $text }
}

function Works([string]$what, [string]$prefix, $r) {
    $exe = Join-Path (Join-Path $prefix "bin") "vibec.exe"
    Check "$what" (($r.code -eq 0) -and ($r.text -match "installed vibec") -and (Test-Path $exe)) $r.text
    $src = Join-Path $prefix "my hello.vibe"
    Set-Content $src "<<`"std.vibe`"`r`n@! () s64 {`r`n  ps(`"hello, installed\n`")`r`n  ^ 0`r`n}"
    $out = Join-Path $prefix "hello.exe"
    & $exe $src -o $out
    Check "$what, and it builds a program" (((& $out) | Out-String).Trim() -eq "hello, installed")
    Check "$what, and nothing is left over" (-not (Test-Path (Join-Path (Join-Path $prefix "bin") "vibec.download")))
}

# the files of a release, made from the compiler under test
$release = Join-Path $Work "release files"
New-Item -ItemType Directory -Force -Path $release | Out-Null
Copy-Item $Vibec (Join-Path $release "vibec-windows-x64.exe")
$sum = (Get-FileHash -Algorithm SHA256 $Vibec).Hash.ToLower()
[IO.File]::WriteAllText((Join-Path $release "SHA256SUMS.txt"), "$sum  vibec-windows-x64.exe`n" + ("0" * 64) + "  vibec-macos`n")
git -C $root archive --format=zip --prefix=vibe-test/ -o (Join-Path $release "source.zip") HEAD vibelang examples SPEC.md README.md LICENSE tests/run.py
# the script by itself, as from the web
$alone = Join-Path $Work "alone"
New-Item -ItemType Directory -Force -Path $alone | Out-Null
$lonely = Join-Path $alone "install.ps1"
Copy-Item $script $lonely

$p = Join-Path $Work "one"
Works "from a vibe folder and the release files" $p (Run $script @("-From", $release, "-Prefix", $p))
Works "once more over the same place" $p (Run $script @("-From", $release, "-Prefix", $p))

# the library beside the compiler must be of the same version
$exe = Join-Path (Join-Path $p "bin") "vibec.exe"
$version = Join-Path (Join-Path (Join-Path $p "vibelang") "stdlib") "VERSION"
$ErrorActionPreference = "Continue"
[IO.File]::WriteAllText($version, "9.0`n")
$r = & $exe (Join-Path $p "my hello.vibe") -o (Join-Path $p "no.exe") 2>&1 | Out-String
Check "a library of another version is refused" (($LASTEXITCODE -eq 2) -and (($r -replace "\s", "") -match "butthelibrary") -and -not (Test-Path (Join-Path $p "no.exe"))) $r
Remove-Item $version
$r = & $exe (Join-Path $p "my hello.vibe") -o (Join-Path $p "no.exe") 2>&1 | Out-String
Check "a library without a version is refused" (($LASTEXITCODE -eq 2) -and (($r -replace "\s", "") -match "withoutaversion")) $r
# the compiler by itself in an empty folder has no library
$solo = Join-Path (Join-Path $Work "solo") "bin"
New-Item -ItemType Directory -Force -Path $solo | Out-Null
Copy-Item $Vibec (Join-Path $solo "vibec.exe")
$r = & (Join-Path $solo "vibec.exe") (Join-Path $p "my hello.vibe") -o (Join-Path $solo "no.exe") 2>&1 | Out-String
Check "alone, without a library, it stops" (($LASTEXITCODE -eq 1) -and (($r -replace "\s", "") -match "hasnolibrary") -and -not (Test-Path (Join-Path $solo "no.exe"))) $r
$ErrorActionPreference = "Stop"
Works "and the installer puts it right" $p (Run $script @("-From", $release, "-Prefix", $p))

$p = Join-Path $Work "two"
Works "without a vibe folder" $p (Run $lonely @("-From", $release, "-Prefix", $p))
Check "only what is needed comes out of the source zip" (-not (Test-Path (Join-Path $p "tests")))

$p = Join-Path $Work "three"
$folder = Join-Path $Work "a vibe folder"
New-Item -ItemType Directory -Force -Path (Join-Path $folder "bin") | Out-Null
foreach ($f in @("vibelang", "examples", "SPEC.md", "README.md", "LICENSE", "install.ps1")) { Copy-Item -Recurse (Join-Path $root $f) $folder }
Copy-Item $Vibec (Join-Path (Join-Path $folder "bin") "vibec.exe")
Works "with bin\vibec.exe in the vibe folder" $p (Run (Join-Path $folder "install.ps1") @("-Prefix", $p))

$wrong = Join-Path $Work "wrong files"
New-Item -ItemType Directory -Force -Path $wrong | Out-Null
Copy-Item (Join-Path $release "*") $wrong
[IO.File]::WriteAllText((Join-Path $wrong "SHA256SUMS.txt"), ("1" * 64) + "  vibec-windows-x64.exe`n")
$p = Join-Path $Work "four"
$r = Run $script @("-From", $wrong, "-Prefix", $p)
Check "a wrong checksum stops it" (($r.code -eq 1) -and ($r.text -match "checksum") -and ($r.text -match "wsl --install") -and -not (Get-ChildItem (Join-Path $p "bin"))) $r.text

$p = Join-Path $Work "five"
$r = Run $lonely @("-Version", "0.0.0", "-Prefix", $p)
Check "no such release: it prints the steps" (($r.code -eq 1) -and ($r.text -match "could not be had") -and ($r.text -match "/releases") -and ($r.text -match "wsl --install")) $r.text

# through iex, as from the web: a failure must not close the window
$p = Join-Path $Work "six"
$text = (Get-Content -Raw $script).Replace('[string]$Prefix = ""', "[string]`$Prefix = '$p'").Replace('$Version = "0.6.0"', '$Version = "0.0.0"')
$one = Join-Path $Work "web.txt"
[IO.File]::WriteAllText($one, $text)
$r = & $shell -NoProfile -Command "iex (Get-Content -Raw '$one'); 'still here'" | Out-String
Check "through iex it leaves the window open" (($r -match "could not be had") -and ($r -match "still here")) $r

Check "it never uses pip" (-not ((Get-Content -Raw $script) -match "\bpip\b|python"))
$own = ((& $Vibec --version) | Out-String).Trim()
Check "its version is the compiler's" ((Get-Content -Raw $script).Contains('$Version = "' + $own.Substring(6) + '"')) $own

Write-Host "$script:bad failed"
if ($script:bad) { exit 1 }
