<#
Makes the recovery USB stick from the small recovery system that every Windows already has (Windows RE).
Nothing is installed or downloaded. Start it with a double-click on "MAKE USB STICK.cmd".

On this computer it only reads; temporary files are removed at the end. The chosen USB stick is ERASED, after you typed its number
and the word ERASE. Internal disks are never offered and are refused.
#>
param([int]$TestDisk = -1)          # -TestDisk works only on GitHub's throwaway test machines
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$program = Split-Path -Parent $here
if (-not (Test-Path (Join-Path $program 'AIComputerDoctorPE.exe'))) { $program = Join-Path $program 'dist\AIComputerDoctor' }
$work = Join-Path $env:SystemDrive ('\aicd_usb_' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$mount = Join-Path $work 'mount'
$mounted = $false
$test = $TestDisk -ge 0 -and $env:GITHUB_ACTIONS -eq 'true' -and $env:RUNNER_ENVIRONMENT -eq 'github-hosted'

function Step([string]$m) { Write-Host ''; Write-Host "== $m" -ForegroundColor Cyan }
function Native([string]$exe, [string[]]$a, [int[]]$ok = @(0)) {
    $out = & $exe @a 2>&1 | Out-String
    if ($ok -notcontains $LASTEXITCODE) { throw "$exe $($a -join ' ') failed ($LASTEXITCODE): $($out.Trim())" }
    return $out
}
function Test-Usb($d) { return $d -and (($d.BusType -eq 'USB') -or $test) -and -not $d.IsBoot -and -not $d.IsSystem }

$me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Windows now asks for permission. Click Yes. A new window opens.'
    try { Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`"" } catch { Write-Host 'Permission was not given. Nothing was changed.' }
    exit 0
}

try {
    Write-Host 'AI Computer Doctor - make the recovery USB stick' -ForegroundColor Green
    if (-not (Test-Path (Join-Path $program 'AIComputerDoctorPE.exe'))) { throw 'Extract the whole zip file first, then start this again from the extracted folder.' }
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'Please make the stick on a normal (Intel or AMD) Windows 10 or 11 computer.' }
    if ((Get-PSDrive $env:SystemDrive.TrimEnd(':')).Free -lt 4GB) { throw "Please free 4 GB on $env:SystemDrive first." }

    # ---- 1. which stick
    if ($test) { $disk = Get-Disk -Number $TestDisk }
    else {
        $sticks = @(Get-Disk | Where-Object { Test-Usb $_ })
        if ($sticks.Count -eq 0) { throw 'No USB stick was found. Plug one in (2 GB or more) and start this again.' }
        Write-Host ''; Write-Host 'USB drives in this computer:'
        foreach ($s in $sticks) {
            $l = @(Get-Partition -DiskNumber $s.Number -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | ForEach-Object { "$($_.DriveLetter):" }) -join ' '
            Write-Host ("  {0}.  {1}   {2:N0} GB   {3}" -f $s.Number, $s.FriendlyName, ($s.Size / 1GB), $l)
        }
        $n = Read-Host 'Type the number of the stick to use (Enter = cancel)'
        $disk = $sticks | Where-Object { "$($_.Number)" -eq $n.Trim() } | Select-Object -First 1
        if (-not $disk) { Write-Host 'Cancelled. Nothing was changed.'; return }
        Write-Host ''; Write-Host "EVERYTHING on '$($disk.FriendlyName)' ($([math]::Round($disk.Size / 1GB)) GB) will be erased." -ForegroundColor Yellow
        if ((Read-Host 'Type ERASE to go on (anything else cancels)') -cne 'ERASE') { Write-Host 'Cancelled. Nothing was changed.'; return }
    }
    if ($disk.Size -lt 1.9GB) { throw 'The stick must hold at least 2 GB.' }

    # ---- 2. the recovery system of this Windows (only copied)
    Step "Copying this computer's recovery system"
    New-Item -ItemType Directory -Path $mount -Force | Out-Null
    $wim = Join-Path $work 'boot.wim'
    $places = @((Join-Path $env:SystemRoot 'System32\Recovery\Winre.wim'))
    $info = (& reagentc.exe /info 2>&1 | Out-String)
    if ($info -match '(?i)harddisk(\d+)\\partition(\d+)(\\[^\r\n]*)') { $places += "\\?\GLOBALROOT\device\harddisk$($Matches[1])\partition$($Matches[2])$($Matches[3].Trim())\Winre.wim" }
    foreach ($p in $places) {
        if (Test-Path -LiteralPath $wim) { break }
        try { [IO.File]::Copy($p, $wim) } catch { & cmd.exe /c copy /b "$p" "$wim" 2>&1 | Out-Null }
        if ((Test-Path -LiteralPath $wim) -and (Get-Item -LiteralPath $wim -Force).Length -lt 100MB) { Remove-Item -LiteralPath $wim -Force }
    }
    if (-not (Test-Path -LiteralPath $wim)) {
        throw 'This Windows has no recovery system of its own (someone removed it). Use another Windows 10 or 11 computer to make the stick.'
    }
    (Get-Item -LiteralPath $wim -Force).Attributes = 'Normal'

    # ---- 3. start the doctor instead of the normal recovery menu
    Step 'Putting the doctor into it (2 to 5 minutes)'
    Native 'dism.exe' @('/English', '/Mount-Image', "/ImageFile:$wim", '/Index:1', "/MountDir:$mount") | Out-Null
    $mounted = $true
    $sys = Join-Path $mount 'Windows\System32'
    $missing = @('bcdboot.exe', 'bcdedit.exe', 'chkdsk.exe', 'dism.exe', 'manage-bde.exe', 'reg.exe', 'robocopy.exe', 'sfc.exe', 'wpeinit.exe', 'wpeutil.exe') | Where-Object { -not (Test-Path (Join-Path $sys $_)) }
    if ($missing) { Write-Host "Not in this recovery system: $($missing -join ', '). The repairs that need it will say so." -ForegroundColor Yellow }
    Copy-Item (Join-Path $here 'start-doctor.cmd') (Join-Path $sys 'start-doctor.cmd') -Force
    Set-Content -Path (Join-Path $sys 'winpeshl.ini') -Encoding Ascii -Value "[LaunchApps]`r`n%SYSTEMROOT%\System32\cmd.exe, /k %SYSTEMROOT%\System32\start-doctor.cmd"
    Native 'dism.exe' @('/English', '/Unmount-Image', "/MountDir:$mount", '/Commit') | Out-Null
    $mounted = $false

    # ---- 4. the stick
    Step 'Erasing and preparing the stick'
    $again = Get-Disk -Number $disk.Number
    if (-not (Test-Usb $again) -or $again.UniqueId -ne $disk.UniqueId -or $again.Size -ne $disk.Size) { throw 'The stick changed while preparing. Nothing on it was changed. Please start again.' }
    $mb = [int][math]::Min(30000, [math]::Floor($disk.Size / 1MB) - 8)          # FAT32 made by Windows can hold 32 GB
    $dp = Join-Path $work 'diskpart.txt'
    Set-Content -Path $dp -Encoding Ascii -Value @("select disk $($disk.Number)", 'clean', 'convert mbr', "create partition primary size=$mb", 'active', 'format fs=fat32 quick label=AICD', 'assign')
    Native 'diskpart.exe' @('/s', $dp) | Out-Null
    $usb = $null
    for ($i = 0; $i -lt 15 -and -not $usb; $i++) { Start-Sleep -Seconds 1; $l = (Get-Partition -DiskNumber $disk.Number -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | Select-Object -First 1).DriveLetter; if ($l) { $usb = "${l}:" } }
    if (-not $usb) { throw 'The stick got no drive letter. Unplug it, plug it in again and start again.' }

    Step "Copying to $usb (5 to 15 minutes on a slow stick)"
    $boot = Join-Path $env:SystemRoot 'Boot'
    foreach ($d in 'sources', 'boot\fonts', 'EFI\Boot', 'EFI\Microsoft\Boot\Fonts') { New-Item -ItemType Directory -Path "$usb\$d" -Force | Out-Null }
    Copy-Item $wim "$usb\sources\boot.wim"
    $sdi = @("$boot\DVD\EFI\boot.sdi", "$boot\DVD\PCAT\boot.sdi", "$env:SystemRoot\System32\Recovery\boot.sdi") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($sdi) { Copy-Item $sdi "$usb\boot\boot.sdi" -Force } else { throw 'boot.sdi was not found in this Windows.' }
    Copy-Item "$boot\EFI\bootmgfw.efi" "$usb\EFI\Boot\bootx64.efi"
    Copy-Item "$boot\EFI\bootmgfw.efi" "$usb\EFI\Microsoft\Boot\bootmgfw.efi"
    Copy-Item "$boot\Fonts\*" "$usb\EFI\Microsoft\Boot\Fonts" -Force
    Copy-Item "$boot\Fonts\*" "$usb\boot\fonts" -Force
    if (Test-Path "$boot\PCAT\bootmgr") { Copy-Item "$boot\PCAT\bootmgr" "$usb\bootmgr" -Force }
    foreach ($s in @(@{ f = "$usb\EFI\Microsoft\Boot\BCD"; l = 'winload.efi' }, @{ f = "$usb\boot\BCD"; l = 'winload.exe' })) {
        $f = $s.f
        Native 'bcdedit.exe' @('/createstore', $f) | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/create', '{ramdiskoptions}') | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/set', '{ramdiskoptions}', 'ramdisksdidevice', 'boot') | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/set', '{ramdiskoptions}', 'ramdisksdipath', '\boot\boot.sdi') | Out-Null
        $out = Native 'bcdedit.exe' @('/store', $f, '/create', '/d', 'AI Computer Doctor', '/application', 'osloader')
        $id = [regex]::Match($out, '\{[0-9a-fA-F-]{36}\}').Value
        if (-not $id) { throw 'The start-up menu of the stick could not be made.' }
        foreach ($v in @(@('device', 'ramdisk=[boot]\sources\boot.wim,{ramdiskoptions}'), @('osdevice', 'ramdisk=[boot]\sources\boot.wim,{ramdiskoptions}'),
                @('path', "\windows\system32\boot\$($s.l)"), @('systemroot', '\windows'), @('winpe', 'yes'), @('detecthal', 'yes'))) {
            Native 'bcdedit.exe' (@('/store', $f, '/set', $id) + $v) | Out-Null
        }
        Native 'bcdedit.exe' @('/store', $f, '/create', '{bootmgr}', '/d', 'AI Computer Doctor') | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/set', '{bootmgr}', 'device', 'boot') | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/set', '{bootmgr}', 'timeout', '0') | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/default', $id) | Out-Null
        Native 'bcdedit.exe' @('/store', $f, '/displayorder', $id) | Out-Null
    }
    Native 'robocopy.exe' @($program, "$usb\AIComputerDoctor", '/E', '/XD', 'data', '/NFL', '/NDL', '/NJH', '/NJS') @(0, 1, 2, 3, 4, 5, 6, 7) | Out-Null
    Set-Content -Path "$usb\AIComputerDoctor\portable.txt" -Value 'History and reports are kept on this USB stick.' -Encoding Ascii
    foreach ($n in 'START-HERE.txt', 'START.cmd') { Copy-Item (Join-Path $here "usb\$n") "$usb\$n" -Force }

    Step 'Checking the stick'
    if ((Get-FileHash $wim).Hash -ne (Get-FileHash "$usb\sources\boot.wim").Hash) { throw 'The copy on the stick is damaged. The stick may be broken; try another one.' }
    foreach ($n in 'AIComputerDoctor\AIComputerDoctorPE.exe', 'EFI\Boot\bootx64.efi', 'EFI\Microsoft\Boot\BCD', 'boot\BCD', 'boot\boot.sdi', 'START-HERE.txt') { if (-not (Test-Path "$usb\$n")) { throw "$n is missing on the stick." } }
    Write-Host ''
    Write-Host "DONE. The stick $usb is ready." -ForegroundColor Green
    Write-Host 'PC that does not start: plug in the stick, switch the PC on and tap the boot menu key (F12, F9, F11, F8 or Esc).'
    Write-Host 'PC that works: open the stick and double-click START.cmd'
} catch {
    Write-Host ''; Write-Host "STOPPED: $($_.Exception.Message)" -ForegroundColor Red
    $failed = $true
} finally {
    if ($mounted) { & dism.exe /English /Unmount-Image "/MountDir:$mount" /Discard 2>&1 | Out-Null }
    if (Test-Path $work) { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }     # only this script's own new folder
}
if ($failed) { exit 1 }
