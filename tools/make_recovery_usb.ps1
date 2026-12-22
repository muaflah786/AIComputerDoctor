<#
Makes the AI Computer Doctor recovery USB stick (Windows PE + the USB Recovery Doctor).

Needs, on a working Windows PC, run as administrator:
  1. the built program:  dist\AIComputerDoctor  (build_exe.bat)
  2. Microsoft's free Windows ADK and its "Windows PE add-on":
     https://learn.microsoft.com/windows-hardware/get-started/adk-install
     (only "Deployment Tools" is needed from the ADK)

  powershell -ExecutionPolicy Bypass -File tools\make_recovery_usb.ps1            -> ISO file only
  powershell -ExecutionPolicy Bypass -File tools\make_recovery_usb.ps1 -Drive E:  -> also the USB stick E:
The USB stick is ERASED. The script only accepts a USB drive, never an internal disk, and asks you to
type its letter again before anything is written.
#>
param(
    [string]$Drive = '',
    [string]$Build = '',
    [string]$Work = ''
)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
if (-not $Build) {
    # shipped inside the built program (<program>\recovery\) or run from the source folder (tools\)
    if (Test-Path (Join-Path $repo 'AIComputerDoctorPE.exe')) { $Build = $repo } else { $Build = Join-Path $repo 'dist\AIComputerDoctor' }
}
if (-not $Work) { $Work = Join-Path $env:TEMP 'aicd_winpe' }

function Stop-Aicd([string]$Message) { Write-Host ''; Write-Host "STOPPED: $Message" -ForegroundColor Red; exit 1 }
function Write-Step([string]$Message) { Write-Host ''; Write-Host "== $Message" -ForegroundColor Cyan }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Asking for administrator permission (a new window opens)...'
    $argList = "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`" -Build `"$Build`" -Work `"$Work`""
    if ($Drive) { $argList += " -Drive $($Drive.TrimEnd('\'))" }
    try { Start-Process -FilePath powershell.exe -Verb RunAs -ArgumentList $argList } catch { Stop-Aicd 'Administrator permission was not given.' }
    exit 0
}
if (-not (Test-Path (Join-Path $Build 'AIComputerDoctorPE.exe'))) {
    Stop-Aicd "The built program was not found in $Build. Run build_exe.bat first."
}

$kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\Assessment and Deployment Kit'
$copype = Join-Path $kits 'Windows Preinstallation Environment\copype.cmd'
$makeMedia = Join-Path $kits 'Windows Preinstallation Environment\MakeWinPEMedia.cmd'
$ocs = Join-Path $kits 'Windows Preinstallation Environment\amd64\WinPE_OCs'
$env_bat = Join-Path $kits 'Deployment Tools\DandISetEnv.bat'
if (-not ((Test-Path $copype) -and (Test-Path $env_bat))) {
    Stop-Aicd ("Microsoft's Windows ADK with the Windows PE add-on is not installed. Both are free: " +
               'https://learn.microsoft.com/windows-hardware/get-started/adk-install (install Deployment Tools, then the Windows PE add-on).')
}

# check the USB stick before spending time on the build
$usb = $null
if ($Drive) {
    $letter = $Drive.TrimEnd(':', '\').ToUpper()
    if ($letter -notmatch '^[D-Z]$') { Stop-Aicd "'$Drive' is not a drive letter." }
    $part = Get-Partition -DriveLetter $letter -ErrorAction SilentlyContinue
    if (-not $part) { Stop-Aicd "Drive $letter`: was not found." }
    $disk = Get-Disk -Number $part.DiskNumber
    if ($disk.BusType -ne 'USB') { Stop-Aicd "Drive $letter`: is not a USB drive (it is $($disk.BusType)). Internal disks are never used." }
    if ($disk.IsBoot -or $disk.IsSystem) { Stop-Aicd "Drive $letter`: is on the disk Windows runs from." }
    $gb = [math]::Round($disk.Size / 1GB, 1)
    if ($gb -lt 2) { Stop-Aicd 'The USB stick must hold at least 2 GB.' }
    $usb = @{ Letter = $letter; Name = $disk.FriendlyName; Size = $gb }
}

Write-Step 'Preparing Windows PE (a few minutes)'
if (Test-Path $Work) { cmd /c "rmdir /s /q `"$Work`"" | Out-Null }
cmd /c "call `"$env_bat`" >nul && call `"$copype`" amd64 `"$Work`"" | Out-Null
if (-not (Test-Path (Join-Path $Work 'media\sources\boot.wim'))) { Stop-Aicd 'copype did not create Windows PE.' }

$mount = Join-Path $Work 'mount'
Write-Step 'Adding WMI, PowerShell, storage and BitLocker support'
Dism /Mount-Image /ImageFile:"$Work\media\sources\boot.wim" /Index:1 /MountDir:"$mount" | Out-Null
try {
    $packages = 'WinPE-WMI', 'WinPE-NetFx', 'WinPE-Scripting', 'WinPE-PowerShell', 'WinPE-StorageWMI',
                'WinPE-DismCmdlets', 'WinPE-SecureStartup', 'WinPE-EnhancedStorage'
    foreach ($p in $packages) {
        $cab = Join-Path $ocs "$p.cab"
        $lang = Join-Path $ocs "en-us\$($p)_en-us.cab"
        if (Test-Path $cab) { Dism /Image:"$mount" /Add-Package /PackagePath:"$cab" | Out-Null }
        if (Test-Path $lang) { Dism /Image:"$mount" /Add-Package /PackagePath:"$lang" | Out-Null }
    }
    $startnet = @'
@echo off
wpeinit
title AI Computer Doctor - USB Recovery
rem the USB stick first; then a copy on the computer's disk (start-up menu entry made by the doctor)
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do (
  if exist %%d:\AIComputerDoctor\AIComputerDoctorPE.exe (
    %%d:\AIComputerDoctor\AIComputerDoctorPE.exe
    goto done
  )
)
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do (
  if exist %%d:\AICD-Recovery\AIComputerDoctor\AIComputerDoctorPE.exe (
    %%d:\AICD-Recovery\AIComputerDoctor\AIComputerDoctorPE.exe
    goto done
  )
)
echo The AIComputerDoctor folder was not found on the USB stick.
:done
echo.
echo Type "exit" to restart, or use the commands of this prompt.
'@
    Set-Content -Path (Join-Path $mount 'Windows\System32\startnet.cmd') -Value $startnet -Encoding Ascii
    Dism /Unmount-Image /MountDir:"$mount" /Commit | Out-Null
} catch {
    Dism /Unmount-Image /MountDir:"$mount" /Discard | Out-Null
    throw
}

Write-Step 'Copying the program next to Windows PE'
robocopy "$Build" "$Work\media\AIComputerDoctor" /E /XD data /NFL /NDL /NJH /NJS | Out-Null
# simple start files at the top of the stick (START-HERE.txt explains both uses; START.cmd opens the app)
$usbFiles = Join-Path $here 'usb'
foreach ($f in 'START-HERE.txt', 'START.cmd') {
    if (Test-Path (Join-Path $usbFiles $f)) { Copy-Item (Join-Path $usbFiles $f) (Join-Path "$Work\media" $f) -Force }
}
Set-Content -Path "$Work\media\AIComputerDoctor\portable.txt" -Value 'History and reports are kept on this USB stick.' -Encoding Ascii

$iso = Join-Path (Split-Path -Parent $Build) 'AIComputerDoctor-Recovery.iso'
Write-Step "Writing the ISO file: $iso"
cmd /c "call `"$env_bat`" >nul && call `"$makeMedia`" /ISO /F `"$Work`" `"$iso`"" | Out-Null
if (-not (Test-Path $iso)) { Stop-Aicd 'The ISO file was not created.' }

if ($usb) {
    Write-Host ''
    Write-Host "USB stick: $($usb.Letter): $($usb.Name), $($usb.Size) GB" -ForegroundColor Yellow
    Write-Host 'EVERYTHING ON THIS USB STICK WILL BE ERASED.' -ForegroundColor Yellow
    $typed = Read-Host 'Type the drive letter again to erase it and make the recovery stick (anything else cancels)'
    if ($typed.TrimEnd(':').ToUpper() -ne $usb.Letter) { Write-Host 'Cancelled. The ISO file was still made.'; exit 0 }
    Write-Step 'Writing the USB stick (it is formatted as FAT32)'
    cmd /c "call `"$env_bat`" >nul && call `"$makeMedia`" /UFD /F `"$Work`" $($usb.Letter):" | Out-Null
    if (-not (Test-Path "$($usb.Letter):\AIComputerDoctor\AIComputerDoctorPE.exe")) { Stop-Aicd 'The USB stick was not written completely.' }
    Write-Host ''
    Write-Host "Done. Start the broken computer from this USB stick (boot menu key: often F12, F11, F9 or Esc)." -ForegroundColor Green
    Write-Host 'The same stick also runs the normal program inside Windows: open \AIComputerDoctor\AIComputerDoctor.exe.'
} else {
    Write-Host ''
    Write-Host "Done: $iso" -ForegroundColor Green
    Write-Host 'To make a USB stick, run again with -Drive E: (your stick''s letter), or write the ISO with a tool such as Rufus.'
}
