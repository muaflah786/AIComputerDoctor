"""Execute real check scripts under PowerShell 7 with Windows-only cmdlets replaced by stubs.

PowerShell resolves functions before cmdlets, so defining e.g. `function Get-CimInstance` in front
of a script lets us run its genuine parsing/shaping logic on any OS. The JSON result is then fed
into the Python analyser, giving an end-to-end test of check script + analyser.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path

from aicd.core.models import CheckContext
from aicd.modules import CHECKS

PWSH = os.environ.get("AICD_PWSH")

NETSH_INTERFACES = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6 AX201 160MHz
    State                  : disconnected
    Radio status           : Hardware On
                             Software On
"""
NETSH_PROFILES = """
Profiles on interface Wi-Fi:

Group policy profiles (read only)
---------------------------------
    <None>

User profiles
-------------
    All User Profile     : HomeNet
    All User Profile     : Office-5G
"""
NETSH_NETWORKS = """
Interface name : Wi-Fi
There are 2 networks currently visible.

SSID 1 : Neighbour
    Network type            : Infrastructure
SSID 2 : HomeNet
    Network type            : Infrastructure
"""
POWERCFG_QUERY = """
Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)
  GUID Alias: SCHEME_BALANCED
  Subgroup GUID: 54533251-82be-4824-96c1-47b60b740d00  (Processor power management)
    Power Setting GUID: bc5038f7-23e0-4960-96da-33abaf5935ec  (Maximum processor state)
      Current AC Power Setting Index: 0x00000032
      Current DC Power Setting Index: 0x00000064
"""


def native_stub(mapping: dict[str, str]) -> str:
    cases = "\n".join(f"    if ($key -like '{k}') {{ return @{{ code = 0; output = @'\n{v}\n'@ }} }}" for k, v in mapping.items())
    return f"""
function Get-AicdNative([string]$File, [string[]]$Arguments) {{
    $key = ((Split-Path $File -Leaf) + ' ' + ($Arguments -join ' '))
{cases}
    return @{{ code = 1; output = 'not stubbed' }}
}}
"""


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "set AICD_PWSH to a PowerShell binary to run these tests")
class ScriptRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from aicd.core.executor import PowerShellRunner
        cls.runner = PowerShellRunner()

    def run_check(self, check_id, stubs, symptoms=()):
        check = CHECKS[check_id]
        res = self.runner.run(stubs + "\n" + check.script, timeout=60)
        self.assertTrue(res.ok, f"{check_id}: {res.error}")
        findings = check.analyze(res.data, CheckContext(True, set(symptoms), ""))
        return res.data, [f.id for f in findings]

    def test_services_script(self):
        stubs = r"""
function Get-CimInstance { param($ClassName, $Filter, $ErrorAction)
    if ($Filter -match "Name='Audiosrv'") { return [pscustomobject]@{ Name = 'Audiosrv'; DisplayName = 'Windows Audio'; State = 'Stopped'; StartMode = 'Auto'; ExitCode = 1077 } }
    if ($Filter -match "Name='AudioEndpointBuilder'") { return [pscustomobject]@{ Name = 'AudioEndpointBuilder'; DisplayName = 'AEB'; State = 'Running'; StartMode = 'Auto'; ExitCode = 0 } }
}"""
        data, ids = self.run_check("audio.services", stubs, {"no_sound"})
        self.assertEqual(len(data["services"]), 2)
        self.assertEqual(ids, ["service.stopped"])

    def test_device_problems_script(self):
        stubs = r"""
function Get-CimInstance { param($ClassName, $Filter, $ErrorAction)
    @([pscustomobject]@{ Name = 'Realtek Audio'; PNPDeviceID = 'HDAUDIO\FUNC_01'; PNPClass = 'MEDIA'; ConfigManagerErrorCode = 10; Status = 'Error'; Present = $true },
      [pscustomobject]@{ Name = 'USB Hub'; PNPDeviceID = 'USB\ROOT'; PNPClass = 'USB'; ConfigManagerErrorCode = 0; Status = 'OK'; Present = $true },
      [pscustomobject]@{ Name = 'Old phone'; PNPDeviceID = 'USB\X'; PNPClass = 'WPD'; ConfigManagerErrorCode = 45; Status = 'Unknown'; Present = $false })
}"""
        data, ids = self.run_check("audio.devices", stubs, {"no_sound"})
        self.assertEqual(data["total"], 1)
        self.assertEqual(ids, ["device.problem"])
        data, ids = self.run_check("drv.problems", stubs, {"driver_problem"})
        self.assertEqual(len(data["problems"]), 1, "code 45 (disconnected) must be ignored")

    def test_wifi_script_parses_netsh(self):
        stubs = native_stub({"netsh.exe wlan show interfaces": NETSH_INTERFACES, "netsh.exe wlan show profiles": NETSH_PROFILES,
                             "netsh.exe wlan show networks": NETSH_NETWORKS})
        data, ids = self.run_check("net.wifi", stubs, {"wifi_problem"})
        self.assertEqual(data["state"], "disconnected")
        self.assertEqual(data["profiles"], ["HomeNet", "Office-5G"])
        self.assertEqual(data["visible"], ["Neighbour", "HomeNet"])
        self.assertEqual(ids, ["net.wifi_disconnected"])

    def test_power_thermal_parses_powercfg(self):
        stubs = native_stub({"powercfg.exe /query*": POWERCFG_QUERY}) + r"""
function Get-CimInstance { param($ClassName, $Namespace, $Filter, $ErrorAction)
    if ($ClassName -eq 'Win32_PerfFormattedData_Counters_ThermalZoneInformation') { return [pscustomobject]@{ Name = 'TZ'; Temperature = 365; PercentPassiveLimit = 100; ThrottleReasons = 0 } }
    if ($ClassName -eq 'Win32_PerfFormattedData_Counters_ProcessorInformation') { return [pscustomobject]@{ PercentProcessorUtility = 20; PercentProcessorPerformance = 99; PercentofMaximumFrequency = 99 } }
}
function Start-Sleep { }"""
        data, ids = self.run_check("power.thermal", stubs, {"slow_pc", "overheating"})
        self.assertEqual(data["max_state_ac"], 50)
        self.assertEqual(data["max_state_dc"], 100)
        self.assertAlmostEqual(data["zones"][0]["celsius"], 91.9, places=1)
        self.assertEqual(ids, ["power.high_temperature", "power.max_state_low"])

    def test_proxy_script(self):
        stubs = r"""
function Get-ItemProperty { param($Path, $Name, $ErrorAction) [pscustomobject]@{ ProxyEnable = 1; ProxyServer = '127.0.0.1:9'; AutoConfigURL = '' } }"""
        data, ids = self.run_check("net.proxy", stubs, {"no_internet"})
        self.assertEqual(data["reachable"], False)
        self.assertEqual(ids, ["net.broken_proxy"])

    def test_update_history_com(self):
        stubs = r"""
function New-Object { param([string]$ComObject, [Parameter(ValueFromRemainingArguments = $true)]$Rest)
    $h1 = [pscustomobject]@{ Operation = 1; Title = 'KB500 Cumulative'; Date = (Get-Date); ResultCode = 4; HResult = -2147024894 }
    $s = [pscustomobject]@{ items = @($h1) }
    $s | Add-Member -MemberType ScriptMethod -Name GetTotalHistoryCount -Value { 1 }
    $s | Add-Member -MemberType ScriptMethod -Name QueryHistory -Value { param($a, $b) $this.items }
    $sess = [pscustomobject]@{ s = $s }
    $sess | Add-Member -MemberType ScriptMethod -Name CreateUpdateSearcher -Value { $this.s }
    return $sess
}
function Get-ChildItem { @() }
function Get-CimInstance { [pscustomobject]@{ FreeSpace = 50GB } }
$env:SystemRoot = '/tmp'; $env:SystemDrive = 'C:'"""
        data, ids = self.run_check("update.history", stubs, {"update_failed"})
        self.assertEqual(data["history"][0]["hresult"], "0x80070002")
        self.assertEqual(ids, ["update.failures"])

    def test_bluetooth_adapter_classification(self):
        stubs = r"""
function Get-CimInstance { param($ClassName, $Filter, $ErrorAction)
    @([pscustomobject]@{ Name = 'Intel(R) Wireless Bluetooth(R)'; PNPDeviceID = 'USB\VID_8087&PID_0026\5'; ConfigManagerErrorCode = 43; Status = 'Error' },
      [pscustomobject]@{ Name = 'Microsoft Bluetooth Enumerator'; PNPDeviceID = 'BTH\MS_BTHBRB\7'; ConfigManagerErrorCode = 0; Status = 'OK' },
      [pscustomobject]@{ Name = 'WH-1000XM4'; PNPDeviceID = 'BTHENUM\{0000110b}'; ConfigManagerErrorCode = 0; Status = 'OK' })
}"""
        data, ids = self.run_check("bt.adapter", stubs, {"bluetooth_problem"})
        self.assertEqual(len(data["adapters"]), 1)
        self.assertEqual(len(data["devices"]), 1)
        self.assertEqual(ids, ["device.problem"])

    def test_storage_health_fsutil_and_counters(self):
        stubs = native_stub({"fsutil.exe behavior*": "NTFS DisableDeleteNotify = 1  (Disabled)\nReFS DisableDeleteNotify = 0",
                             "fsutil.exe dirty*": "Volume - C: is Dirty"}) + r"""
function Get-PhysicalDisk { [pscustomobject]@{ FriendlyName = 'Samsung SSD 860'; MediaType = 'SSD'; BusType = 'SATA'; HealthStatus = 'Healthy'; OperationalStatus = @('OK'); Size = 500GB } }
function Get-StorageReliabilityCounter { [pscustomobject]@{ Temperature = 38; Wear = 5; ReadErrorsUncorrected = 0; WriteErrorsUncorrected = 0 } }
function Get-CimInstance { throw 'no wmi' }
function Get-WinEvent { throw 'no events' }
$env:SystemDrive = 'C:'"""
        data, ids = self.run_check("storage.health", stubs, {"disk_errors"})
        self.assertEqual(data["disks"][0]["wear"], 5)
        self.assertEqual(ids, ["storage.fs_errors", "storage.trim_off"])


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "set AICD_PWSH to a PowerShell binary to run these tests")
class NewFeatureScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from aicd.core.executor import PowerShellRunner
        cls.runner = PowerShellRunner()

    def run_check(self, check_id, stubs, symptoms=()):
        check = CHECKS[check_id]
        res = self.runner.run(stubs + "\n" + check.script, timeout=90)
        self.assertTrue(res.ok, f"{check_id}: {res.error}")
        findings = check.analyze(res.data, CheckContext(True, set(symptoms), ""))
        return res.data, [f.id for f in findings]

    def test_recycle_bin_info_records(self):
        """Parse genuine $I record layouts (Windows 10/11 version 2 and Vista-8.1 version 1)."""
        import struct
        from aicd.modules.recovery import RECYCLE_LIB
        path = "C:\\Users\\Sam\\Documents\\Thesis.docx"
        ft = 133790000000000000                       # a FILETIME in 2024
        v2 = struct.pack("<qqqi", 2, 52000, ft, len(path) + 1) + (path + "\0").encode("utf-16-le")
        v1 = struct.pack("<qqq", 1, 777, ft) + path.encode("utf-16-le").ljust(520, b"\0")
        body = RECYCLE_LIB + f"""
$a = ConvertFrom-AicdRecycleInfo ([Convert]::FromBase64String('{__import__('base64').b64encode(v2).decode()}'))
$b = ConvertFrom-AicdRecycleInfo ([Convert]::FromBase64String('{__import__('base64').b64encode(v1).decode()}'))
$c = ConvertFrom-AicdRecycleInfo ([byte[]]@(1, 2, 3))
@{{ v2 = $a; v1 = $b; junk = ($null -eq $c) }}
"""
        res = self.runner.run(body, timeout=60)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data["v2"]["original"], path)
        self.assertEqual(res.data["v2"]["size"], 52000)
        self.assertTrue(res.data["v2"]["deleted"].startswith("2024-"))
        self.assertEqual(res.data["v1"]["original"], path)
        self.assertEqual(res.data["v1"]["size"], 777)
        self.assertTrue(res.data["junk"])

    def test_brightness_script(self):
        stubs = r"""
function Get-CimInstance { param($ClassName, $Namespace, $Filter, $ErrorAction)
    switch ($ClassName) {
        'WmiMonitorBrightness' { return [pscustomobject]@{ InstanceName = 'DISPLAY\BOE0900\4&1_0'; CurrentBrightness = [byte]30; Active = $true } }
        'Win32_PnPEntity' { return [pscustomobject]@{ Name = 'Generic PnP Monitor'; PNPDeviceID = 'DISPLAY\BOE0900\4&1'; ConfigManagerErrorCode = 0 } }
        'Win32_VideoController' { return [pscustomobject]@{ Name = 'Intel(R) UHD Graphics'; PNPDeviceID = 'PCI\VEN_8086&DEV_9A49\3&1' } }
        'Win32_PowerPlan' { return @([pscustomobject]@{ InstanceID = 'Microsoft:PowerPlan\{381b4222-f694-41f0-9685-ff5bb260df2e}'; IsActive = $true },
                                     [pscustomobject]@{ InstanceID = 'Microsoft:PowerPlan\{a1841308-3541-4fab-bc81-f71556f20b4a}'; IsActive = $false }) }
        'Win32_PowerSettingDataIndex' { return @(
            [pscustomobject]@{ InstanceID = 'Microsoft:PowerSettingDataIndex\{381b4222-f694-41f0-9685-ff5bb260df2e}\AC\{fbd9aa66-9553-4097-ba44-ed6e9d65eab8}'; SettingIndexValue = 0 },
            [pscustomobject]@{ InstanceID = 'Microsoft:PowerSettingDataIndex\{381b4222-f694-41f0-9685-ff5bb260df2e}\DC\{fbd9aa66-9553-4097-ba44-ed6e9d65eab8}'; SettingIndexValue = 1 },
            [pscustomobject]@{ InstanceID = 'Microsoft:PowerSettingDataIndex\{a1841308-3541-4fab-bc81-f71556f20b4a}\AC\{fbd9aa66-9553-4097-ba44-ed6e9d65eab8}'; SettingIndexValue = 1 }) }
        'Win32_Battery' { return [pscustomobject]@{ Name = 'Battery' } }
    }
}"""
        data, found = self.run_check("display.brightness", stubs, {"brightness_stuck", "brightness_changes"})
        self.assertEqual(data["panels"][0]["current"], 30)
        self.assertEqual(data["adaptive_ac"], 0, "only the active plan's value counts")
        self.assertEqual(data["adaptive_dc"], 1)
        self.assertTrue(data["battery"])
        self.assertEqual(sorted(found), ["display.adaptive_brightness", "display.brightness_control"])

    def test_restore_points_script(self):
        stubs = r"""
function Get-CimInstance { param($ClassName, $Namespace, $ErrorAction)
    @([pscustomobject]@{ SequenceNumber = 11; Description = 'Installed Zoom'; CreationTime = '20261210093000.000000-000' },
      [pscustomobject]@{ SequenceNumber = 12; Description = 'Windows Update'; CreationTime = '20261215090000.000000-000' })
}"""
        data, found = self.run_check("recovery.restore_points", stubs, {"undo_recent_change"})
        self.assertEqual([p["sequence"] for p in data["points"]], [12, 11], "newest first")
        self.assertEqual(found, ["recovery.restore_point"])
        denied = "function Get-CimInstance { throw 'Access denied' }"
        data, found = self.run_check("recovery.restore_points", denied, {"undo_recent_change"})
        self.assertEqual(data["access"], "denied")
        self.assertEqual(found, ["recovery.restore_points_locked"])


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "set AICD_PWSH to a PowerShell binary to run these tests")
class ScreenTestScriptTests(unittest.TestCase):
    def test_panel_test_dims_brightens_and_restores(self):
        """Records every brightness the script sets: dark, bright, then exactly the user's level again."""
        from aicd.core.executor import PowerShellRunner
        from aicd.modules.display import BLINK_PANEL
        stubs = r"""
$global:levels = @()
function Get-CimInstance { param($ClassName, $Namespace, $ErrorAction)
    if ($ClassName -eq 'WmiMonitorBrightness') { return [pscustomobject]@{ CurrentBrightness = [byte]62 } }
    return [pscustomobject]@{ Name = 'methods' }
}
function Invoke-CimMethod { param($InputObject, $MethodName, $Arguments) $global:levels += [int]$Arguments.Brightness }
function Start-Sleep { }
"""
        res = PowerShellRunner().run(stubs + BLINK_PANEL + "\n@{ levels = $global:levels }", timeout=60)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data["levels"], [5, 100, 62])
