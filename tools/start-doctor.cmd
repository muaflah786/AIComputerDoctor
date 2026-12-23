@echo off
wpeinit
title AI Computer Doctor - USB Recovery
cls
echo Starting AI Computer Doctor...
rem the USB stick first (it can take some seconds to appear), then a copy on the computer's disk
for /l %%n in (1,1,15) do (
  for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do (
    if exist %%d:\AIComputerDoctor\AIComputerDoctorPE.exe (
      %%d:\AIComputerDoctor\AIComputerDoctorPE.exe
      goto done
    )
  )
  ping -n 3 127.0.0.1 >nul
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
echo Type  wpeutil reboot  to restart, or use the commands of this prompt.
