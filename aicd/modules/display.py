"""Display and graphics: resolution, colour filters, high contrast, brightness, graphics driver, multiple monitors."""
from __future__ import annotations

from ..core.models import OUTCOME_FAILED, OUTCOME_PARTIAL, OUTCOME_REBOOT, OUTCOME_RESOLVED, RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from .common import as_list, num

CATEGORY = "display"
SYM = ("wrong_resolution", "display_colours", "display_flicker", "multi_monitor", "graphics_driver", "black_screen")

DISPLAY_CS = r"""
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
namespace Aicd {
  public class DisplayMode { public string Device { get; set; } public string Name { get; set; } public bool Primary { get; set; }
    public int Width { get; set; } public int Height { get; set; } public int Hz { get; set; } public int MaxWidth { get; set; }
    public int MaxHeight { get; set; } public int MaxHz { get; set; } }
  public static class Displays {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DEVMODE {
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
      public short dmSpecVersion, dmDriverVersion, dmSize, dmDriverExtra; public int dmFields;
      public int dmPositionX, dmPositionY, dmDisplayOrientation, dmDisplayFixedOutput;
      public short dmColor, dmDuplex, dmYResolution, dmTTOption, dmCollate;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
      public short dmLogPixels; public int dmBitsPerPel, dmPelsWidth, dmPelsHeight, dmDisplayFlags, dmDisplayFrequency;
      public int dmICMMethod, dmICMIntent, dmMediaType, dmDitherType, dmReserved1, dmReserved2, dmPanningWidth, dmPanningHeight;
    }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DISPLAY_DEVICE {
      public int cb; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string DeviceName;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceString; public int StateFlags;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceID;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceKey;
    }
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool EnumDisplayDevices(string dev, uint i, ref DISPLAY_DEVICE dd, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int ChangeDisplaySettingsEx(string dev, ref DEVMODE dm, IntPtr hwnd, uint flags, IntPtr p);
    [DllImport("user32.dll")] static extern bool SystemParametersInfo(uint a, uint b, ref HIGHCONTRAST p, uint w);
    [StructLayout(LayoutKind.Sequential)] public struct HIGHCONTRAST { public uint cbSize; public uint dwFlags; public IntPtr lpszDefaultScheme; }
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    public static List<DisplayMode> List() {
      var list = new List<DisplayMode>();
      for (uint i = 0; ; i++) {
        var dd = new DISPLAY_DEVICE(); dd.cb = Marshal.SizeOf(dd);
        if (!EnumDisplayDevices(null, i, ref dd, 0)) break;
        if ((dd.StateFlags & 1) == 0) continue; // not attached to desktop
        var cur = new DEVMODE(); cur.dmSize = (short)Marshal.SizeOf(cur);
        if (!EnumDisplaySettings(dd.DeviceName, -1, ref cur)) continue;
        var m = new DisplayMode(); m.Device = dd.DeviceName; m.Name = dd.DeviceString; m.Primary = (dd.StateFlags & 4) != 0;
        m.Width = cur.dmPelsWidth; m.Height = cur.dmPelsHeight; m.Hz = cur.dmDisplayFrequency;
        var dm = new DEVMODE(); dm.dmSize = (short)Marshal.SizeOf(dm);
        for (int k = 0; EnumDisplaySettings(dd.DeviceName, k, ref dm); k++) {
          if (dm.dmBitsPerPel < 24) continue;
          long area = (long)dm.dmPelsWidth * dm.dmPelsHeight; long best = (long)m.MaxWidth * m.MaxHeight;
          if (area > best || (area == best && dm.dmDisplayFrequency > m.MaxHz)) { m.MaxWidth = dm.dmPelsWidth; m.MaxHeight = dm.dmPelsHeight; m.MaxHz = dm.dmDisplayFrequency; }
        }
        list.Add(m);
      }
      return list;
    }
    public static int SetMode(string device, int w, int h, int hz) {
      var dm = new DEVMODE(); dm.dmSize = (short)Marshal.SizeOf(dm);
      EnumDisplaySettings(device, -1, ref dm);
      dm.dmPelsWidth = w; dm.dmPelsHeight = h; dm.dmFields = 0x80000 | 0x100000;
      if (hz > 0) { dm.dmDisplayFrequency = hz; dm.dmFields |= 0x400000; }
      int test = ChangeDisplaySettingsEx(device, ref dm, IntPtr.Zero, 0x2, IntPtr.Zero); // CDS_TEST
      if (test != 0) return test;
      return ChangeDisplaySettingsEx(device, ref dm, IntPtr.Zero, 0x1, IntPtr.Zero); // CDS_UPDATEREGISTRY
    }
    public static bool HighContrastOn() { var hc = new HIGHCONTRAST(); hc.cbSize = (uint)Marshal.SizeOf(hc); SystemParametersInfo(0x0042, hc.cbSize, ref hc, 0); return (hc.dwFlags & 1) != 0; }
    public static bool SetHighContrast(bool on) { var hc = new HIGHCONTRAST(); hc.cbSize = (uint)Marshal.SizeOf(hc); SystemParametersInfo(0x0042, hc.cbSize, ref hc, 0); if (on) hc.dwFlags |= 1; else hc.dwFlags &= ~1u; return SystemParametersInfo(0x0043, hc.cbSize, ref hc, 3); }
    static void Keys(byte[] keys) { foreach (var k in keys) keybd_event(k, 0, 0, UIntPtr.Zero); System.Threading.Thread.Sleep(80); for (int i = keys.Length - 1; i >= 0; i--) keybd_event(keys[i], 0, 2, UIntPtr.Zero); }
    public static void ToggleColorFilterHotkey() { Keys(new byte[] { 0x5B, 0x11, 0x43 }); }   // Win+Ctrl+C
    public static void ResetGraphicsHotkey() { Keys(new byte[] { 0x5B, 0x11, 0x10, 0x42 }); } // Win+Ctrl+Shift+B
  }
}
"""
LOAD_DISPLAY = "if (-not ('Aicd.Displays' -as [type])) { Add-Type -TypeDefinition @'\n" + DISPLAY_CS + "\n'@ }\n"

MODES_SCRIPT = LOAD_DISPLAY + r"""
$modes = @()
foreach ($m in [Aicd.Displays]::List()) { $modes += [pscustomobject]@{ device = $m.Device; name = $m.Name; primary = $m.Primary; width = $m.Width; height = $m.Height; hz = $m.Hz; max_width = $m.MaxWidth; max_height = $m.MaxHeight; max_hz = $m.MaxHz } }
$connected = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBasicDisplayParams -ErrorAction SilentlyContinue | Where-Object { $_.Active }).Count
@{ displays = $modes; connected_monitors = $connected }
"""

ADAPTERS_SCRIPT = r"""
$gpus = @()
foreach ($v in @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue)) {
    $date = ''; if ($v.DriverDate) { $date = $v.DriverDate.ToString('yyyy-MM-dd') }
    $gpus += [pscustomobject]@{ name = [string]$v.Name; id = [string]$v.PNPDeviceID; code = [int]$v.ConfigManagerErrorCode; status = [string]$v.Status; driver = [string]$v.DriverVersion; date = $date }
}
$tdr = @()
try {
    $tdr = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Id = 4101; StartTime = (Get-Date).AddDays(-14) } -MaxEvents 50 -ErrorAction Stop | ForEach-Object { $_.TimeCreated.ToString('o') })
} catch { }
@{ gpus = $gpus; tdr_events = $tdr }
"""

COLOUR_SCRIPT = LOAD_DISPLAY + r"""
$cf = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\ColorFiltering' -ErrorAction SilentlyContinue
$nl = $null
try {
    $k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\CloudStore\Store\DefaultAccount\Current\default$windows.data.bluelightreduction.bluelightreductionstate\windows.data.bluelightreduction.bluelightreductionstate'
    $data = (Get-ItemProperty -Path $k -Name Data -ErrorAction Stop).Data
    if ($data.Length -gt 18) { $nl = ($data[18] -eq 0x15) }
} catch { }
$mag = @(Get-Process -Name Magnify -ErrorAction SilentlyContinue).Count -gt 0
$magInvert = (Get-ItemProperty -Path 'HKCU:\Software\Microsoft\ScreenMagnifier' -Name Invert -ErrorAction SilentlyContinue).Invert
@{ filter_active = [int]$cf.Active; filter_type = $cf.FilterType; hotkey = [int]$cf.HotkeyEnabled; high_contrast = [Aicd.Displays]::HighContrastOn();
   night_light = $nl; magnifier = $mag; magnifier_invert = [int]$magInvert }
"""

FILTER_NAMES = {0: "greyscale", 1: "inverted colours", 2: "greyscale inverted", 3: "red-green (deuteranopia)",
                4: "red-green (protanopia)", 5: "blue-yellow (tritanopia)"}


def _analyze_modes(data, ctx):
    if not data:
        return []
    out = []
    displays = as_list(data.get("displays"))
    for d in displays:
        w, h, mw, mh = num(d.get("width")), num(d.get("height")), num(d.get("max_width")), num(d.get("max_height"))
        if mw and (w * h) < 0.7 * (mw * mh):
            out.append(Finding(
                id="display.low_resolution", category=CATEGORY, severity="warning",
                confidence=0.85 if "wrong_resolution" in ctx.symptoms else 0.45,
                title=f"The screen resolution is lower than the display supports ({int(w)}×{int(h)})",
                detail=f"'{d.get('name')}' is running at {int(w)}×{int(h)}, but supports {int(mw)}×{int(mh)}. "
                       "A non-native resolution looks blurry or stretched.",
                repairs=["display.set_resolution"],
                params={"device": d.get("device"), "width": int(mw), "height": int(mh), "hz": int(num(d.get("max_hz"))), "_key": d.get("device")},
                evidence=d, symptoms=["wrong_resolution", "display_flicker"]))
        elif d.get("max_hz") and num(d.get("hz")) and num(d.get("hz")) < num(d.get("max_hz")) - 1 and w == mw and h == mh \
                and ("display_flicker" in ctx.symptoms or "wrong_resolution" in ctx.symptoms):
            out.append(Finding(
                id="display.low_refresh", category=CATEGORY, severity="info", confidence=0.6,
                title=f"The refresh rate is {int(num(d.get('hz')))} Hz instead of {int(num(d.get('max_hz')))} Hz",
                detail="A lower refresh rate than the display supports can cause visible flicker or choppy motion.",
                repairs=["display.set_resolution"],
                params={"device": d.get("device"), "width": int(mw), "height": int(mh), "hz": int(num(d.get("max_hz"))), "_key": d.get("device")},
                evidence=d, symptoms=["display_flicker"]))
    connected = int(num(data.get("connected_monitors")))
    if connected > len(displays) and displays:
        out.append(Finding(
            id="display.monitor_unused", category=CATEGORY, severity="warning",
            confidence=0.85 if "multi_monitor" in ctx.symptoms else 0.5,
            title="A connected monitor is not being used",
            detail=f"{connected} monitors are connected but Windows shows the desktop on only {len(displays)}.",
            repairs=["display.extend"], params={"_key": "extend"}, evidence=data, symptoms=["multi_monitor"]))
    elif "multi_monitor" in ctx.symptoms and connected <= 1:
        out.append(Finding(
            id="display.second_not_detected", category=CATEGORY, severity="warning", confidence=0.6,
            title="Only one monitor is detected",
            detail="Windows does not detect a second monitor.", params={"_key": "second"},
            repairs=["display.reset_graphics", "device.rescan"], symptoms=["multi_monitor"],
            advice="Check that the monitor is switched on, set to the right input (HDMI/DisplayPort), and the cable is firmly connected at both ends."))
    return out


def _analyze_adapters(data, ctx):
    from ..nlp.classifier import load_kb
    from .common import device_finding
    if not data:
        return []
    out = []
    for g in as_list(data.get("gpus")):
        name = g.get("name") or ""
        if int(g.get("code") or 0) not in (0, 45, 24):
            out.append(device_finding(g, CATEGORY, list(SYM), load_kb(), confidence=0.9, what="graphics adapter"))
        elif "Basic Display" in name or "Basic Render" in name:
            out.append(Finding(
                id="display.basic_driver", category=CATEGORY, severity="critical", confidence=0.9,
                title="No proper graphics driver is installed",
                detail="Windows is using the 'Microsoft Basic Display Adapter', a fallback driver with wrong resolutions, no brightness control and poor performance.",
                repairs=["driver.windows_update", "device.rescan"], params={"instance_id": g.get("id"), "_key": g.get("id")},
                evidence=g, symptoms=list(SYM) + ["slow_pc"],
                advice="If Windows Update has no driver, download it from NVIDIA, AMD, Intel or the computer manufacturer."))
    tdr = as_list(data.get("tdr_events"))
    if len(tdr) >= 2:
        gpu = next((g for g in as_list(data.get("gpus")) if "Basic" not in (g.get("name") or "")), {})
        out.append(Finding(
            id="display.driver_crashes", category=CATEGORY, severity="critical", confidence=0.85,
            title=f"The graphics driver stopped responding {len(tdr)} times in two weeks",
            detail=f"Windows had to recover the graphics driver ({gpu.get('name', 'GPU')}, version {gpu.get('driver', '?')}). "
                   "This causes black screens, flicker and app crashes.",
            repairs=["driver.windows_update"], params={"instance_id": gpu.get("id"), "_key": "tdr"},
            evidence={"events": tdr[:10], "gpu": gpu}, symptoms=["display_flicker", "black_screen", "graphics_driver", "app_crash"],
            advice="Install the latest driver from the graphics card maker. If it keeps happening, check GPU temperatures."))
    return out


def _analyze_colour(data, ctx):
    if not data:
        return []
    out = []
    if int(num(data.get("filter_active"))) == 1:
        ftype = FILTER_NAMES.get(int(num(data.get("filter_type"))), "a colour filter")
        out.append(Finding(
            id="display.color_filter", category=CATEGORY, severity="critical", confidence=0.93,
            title=f"A colour filter is turned on ({ftype})",
            detail="Windows' accessibility colour filter is changing all screen colours. It is often switched on by accident with Win+Ctrl+C.",
            repairs=["display.color_filter_off"], params={"_key": "filter"}, evidence=data, symptoms=["display_colours"]))
    if data.get("high_contrast"):
        out.append(Finding(
            id="display.high_contrast", category=CATEGORY, severity="critical", confidence=0.9,
            title="High contrast mode is on",
            detail="Contrast themes replace normal colours with high-contrast ones (often turned on by Left Alt+Left Shift+Print Screen).",
            repairs=["display.high_contrast_off"], params={"_key": "hc"}, evidence=data, symptoms=["display_colours"]))
    if data.get("magnifier") and int(num(data.get("magnifier_invert"))) == 1:
        out.append(Finding(
            id="display.magnifier_invert", category=CATEGORY, severity="critical", confidence=0.85,
            title="Magnifier is inverting the screen colours",
            detail="The Windows Magnifier is running with colour inversion.",
            repairs=["display.close_magnifier"], params={"_key": "mag"}, symptoms=["display_colours"]))
    if data.get("night_light") and "display_colours" in ctx.symptoms:
        out.append(Finding(
            id="display.night_light", category=CATEGORY, severity="info", confidence=0.55,
            title="Night light is on (yellow/orange screen tint)",
            detail="Night light reduces blue light, which gives the screen a warm yellow tint. This is intentional, not a fault.",
            params={"_key": "nl"}, symptoms=["display_colours"],
            advice="Turn it off in Quick Settings (Win+A) > Night light, or adjust its schedule in Settings > Display."))
    return out


def _verify_filter(results: dict, params: dict, output=None):
    d = results.get("display.colour") or {}
    if int(num(d.get("filter_active"))) == 0:
        if (output or {}).get("signout"):
            return OUTCOME_REBOOT, "The colour filter setting is off; sign out and back in for it to disappear."
        return OUTCOME_RESOLVED, "The colour filter is off (confirmed)."
    return OUTCOME_FAILED, "The colour filter is still on."


# ---------------------------------------------------------------- brightness
DDC_CS = r"""
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
namespace Aicd {
  public class ExtMonitor { public int Index { get; set; } public string Name { get; set; } public bool Supported { get; set; }
    public int Current { get; set; } public bool Ok { get; set; } }
  public static class Ddc {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct PHYSICAL_MONITOR { public IntPtr hPhysicalMonitor;
      [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szPhysicalMonitorDescription; }
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    public delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdc, ref RECT rect, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc proc, IntPtr data);
    [DllImport("dxva2.dll")] static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr hMonitor, out uint count);
    [DllImport("dxva2.dll", CharSet = CharSet.Unicode)] static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr hMonitor, uint count, [Out] PHYSICAL_MONITOR[] monitors);
    [DllImport("dxva2.dll")] static extern bool GetMonitorBrightness(IntPtr h, out uint min, out uint cur, out uint max);
    [DllImport("dxva2.dll")] static extern bool SetMonitorBrightness(IntPtr h, uint value);
    [DllImport("dxva2.dll")] static extern bool DestroyPhysicalMonitors(uint count, PHYSICAL_MONITOR[] monitors);
    static int Percent(uint min, uint cur, uint max) { if (max <= min || cur <= min) return 0; return (int)((cur - min) * 100 / (max - min)); }
    static List<ExtMonitor> Walk(int setPercent) {
      var result = new List<ExtMonitor>();
      var handles = new List<IntPtr>();
      MonitorEnumProc cb = delegate(IntPtr h, IntPtr dc, ref RECT r, IntPtr d) { handles.Add(h); return true; };
      EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, cb, IntPtr.Zero);
      GC.KeepAlive(cb);
      int index = 0;
      foreach (var h in handles) {
        uint n;
        if (!GetNumberOfPhysicalMonitorsFromHMONITOR(h, out n) || n == 0) continue;
        var arr = new PHYSICAL_MONITOR[n];
        if (!GetPhysicalMonitorsFromHMONITOR(h, n, arr)) continue;
        try {
          foreach (var pm in arr) {
            var m = new ExtMonitor(); m.Index = index++; m.Name = pm.szPhysicalMonitorDescription;
            uint min, cur, max;
            if (GetMonitorBrightness(pm.hPhysicalMonitor, out min, out cur, out max) && max > min) {
              m.Supported = true;
              if (setPercent >= 0) {
                uint target = min + (uint)((max - min) * (uint)setPercent / 100);
                m.Ok = SetMonitorBrightness(pm.hPhysicalMonitor, target);
                System.Threading.Thread.Sleep(300);
                GetMonitorBrightness(pm.hPhysicalMonitor, out min, out cur, out max);
              }
              m.Current = Percent(min, cur, max);
            }
            result.Add(m);
          }
        } finally { DestroyPhysicalMonitors(n, arr); }
      }
      return result;
    }
    public static List<ExtMonitor> List() { return Walk(-1); }
    public static List<ExtMonitor> SetAll(int percent) { return Walk(Math.Max(0, Math.Min(100, percent))); }
  }
}
"""

LOAD_DDC = "if (-not ('Aicd.Ddc' -as [type])) { Add-Type -TypeDefinition @'\n" + DDC_CS + "\n'@ }\n"
SUB_VIDEO = "7516b95f-f776-4464-8c53-06167f40cc99"
ADAPTBRIGHT = "fbd9aa66-9553-4097-ba44-ed6e9d65eab8"
VIDEOLEVEL = "aded5e82-b909-4619-9949-f5d71dac0bcb"

PLAN_VALUES_LIB = r"""
function Get-AicdPlanValue([string]$setting) {
    $v = @{ ac = $null; dc = $null }
    try {
        $plan = @(Get-CimInstance -Namespace root/cimv2/power -ClassName Win32_PowerPlan -ErrorAction Stop | Where-Object { $_.IsActive })[0]
        $pg = ([string]$plan.InstanceID) -replace '^.*\\', ''
        foreach ($i in @(Get-CimInstance -Namespace root/cimv2/power -ClassName Win32_PowerSettingDataIndex -ErrorAction Stop |
                         Where-Object { $_.InstanceID -like ('*' + $pg + '*{' + $setting + '}') })) {
            if ($i.InstanceID -match '\\AC\\') { $v.ac = [int]$i.SettingIndexValue } else { $v.dc = [int]$i.SettingIndexValue }
        }
    } catch { }
    $v
}
function Set-AicdPlanValue([string]$setting, $ac, $dc) {
    if ($null -ne $ac) { [void](Get-AicdNative 'powercfg.exe' @('/setacvalueindex', 'SCHEME_CURRENT', '""" + SUB_VIDEO + r"""', $setting, [string]$ac)) }
    if ($null -ne $dc) { [void](Get-AicdNative 'powercfg.exe' @('/setdcvalueindex', 'SCHEME_CURRENT', '""" + SUB_VIDEO + r"""', $setting, [string]$dc)) }
    [void](Get-AicdNative 'powercfg.exe' @('/setactive', 'SCHEME_CURRENT'))
}
"""

BRIGHTNESS_SCRIPT = LOAD_DDC + PLAN_VALUES_LIB + r"""
$panels = @(); $wmi = 'ok'
try {
    foreach ($m in @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction Stop)) {
        $panels += [pscustomobject]@{ instance = [string]$m.InstanceName; current = [int]$m.CurrentBrightness; active = [bool]$m.Active }
    }
} catch { $wmi = $_.Exception.Message }
$external = @()
try { $external = @([Aicd.Ddc]::List() | ForEach-Object { [pscustomobject]@{ index = $_.Index; name = $_.Name; supported = $_.Supported; current = $_.Current } }) } catch { }
$monitors = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Monitor'" -ErrorAction SilentlyContinue |
    ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; id = [string]$_.PNPDeviceID; code = [int]$_.ConfigManagerErrorCode } })
$gpus = @(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | ForEach-Object { [pscustomobject]@{ name = [string]$_.Name; id = [string]$_.PNPDeviceID } })
$adaptive = Get-AicdPlanValue '""" + ADAPTBRIGHT + r"""'
$battery = (@(Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue).Count -gt 0)
@{ panels = $panels; wmi = $wmi; external = $external; monitors = $monitors; gpus = $gpus; adaptive_ac = $adaptive.ac; adaptive_dc = $adaptive.dc; battery = $battery }
"""

BRIGHT_SYM = ("brightness_stuck", "brightness_changes", "brightness_no_effect")

# Visible tests: dim the screen, brighten it, then put the level back, so the person can judge it.
BLINK_PANEL = r"""
$ms = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop)
if ($ms.Count -eq 0) { throw 'The display driver does not offer brightness control.' }
$cur = [int](@(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction Stop)[0].CurrentBrightness)
function Set-AicdLevel([int]$v) { foreach ($m in $ms) { [void](Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{ Timeout = [uint32]1; Brightness = [byte]$v }) } }
Start-Sleep -Seconds 2
try {
    Set-AicdLevel 5;   Start-Sleep -Milliseconds 1800
    Set-AicdLevel 100; Start-Sleep -Milliseconds 1800
} finally { Set-AicdLevel $cur }
@{ shown = $true; restored = $cur }
"""
BLINK_EXTERNAL = LOAD_DDC + r"""
$before = @([Aicd.Ddc]::List() | Where-Object { $_.Supported })
if ($before.Count -eq 0) { throw 'The monitor does not accept brightness commands.' }
Start-Sleep -Seconds 2
try {
    [void][Aicd.Ddc]::SetAll(5);   Start-Sleep -Milliseconds 1800
    [void][Aicd.Ddc]::SetAll(100); Start-Sleep -Milliseconds 1800
} finally { [void][Aicd.Ddc]::SetAll([int]$before[0].Current) }
@{ shown = $true; restored = $before[0].Current }
"""
SCREEN_TEST_WATCH = "Look at your screen now: in 2 seconds it will go dark, then bright, then back to normal."
SCREEN_TEST_QUESTION = "Did your screen go dark and then bright just now?"
_LEVELS = (100, 75, 50, 25)


def _level_choices(current=None):
    return [{"value": v, "label": f"{v}%" + ("  (about the current level)" if current is not None and abs(v - current) < 13 else "")}
            for v in _LEVELS]


def _analyze_brightness(data, ctx):
    from ..nlp.classifier import load_kb
    from .common import device_finding
    if not data:
        return []
    out = []
    for m in as_list(data.get("monitors")):
        if int(num(m.get("code"))) not in (0, 45, 24):
            out.append(device_finding(m, CATEGORY, list(BRIGHT_SYM) + ["black_screen"], load_kb(), confidence=0.9, what="monitor"))
    wants = set(BRIGHT_SYM) & ctx.symptoms
    if not wants:
        return out
    if 1 in (data.get("adaptive_ac"), data.get("adaptive_dc")):
        out.append(Finding(
            id="display.adaptive_brightness", category=CATEGORY, severity="info", confidence=0.9,
            title="Adaptive brightness is changing the screen brightness automatically",
            detail="Windows adjusts the brightness by itself using the light sensor, which overrides the level you set.",
            repairs=["display.adaptive_brightness_off"], params={"_key": "adaptive"}, evidence=data, symptoms=list(BRIGHT_SYM)))
    no_effect = "brightness_no_effect" in wants
    if not ({"brightness_stuck", "brightness_no_effect"} & wants):
        return out
    gpus = [g for g in as_list(data.get("gpus")) if g.get("id")]
    gpu = next((g for g in gpus if "Basic" not in (g.get("name") or "")), gpus[0] if gpus else {})
    panels = as_list(data.get("panels"))
    external = [e for e in as_list(data.get("external")) if e.get("supported")]
    monitor = next((m for m in as_list(data.get("monitors")) if str(m.get("id") or "").upper().startswith("DISPLAY\\")), {})
    if panels:
        cur = int(num(panels[0].get("current")))
        driver = ["driver.windows_update"] if gpu.get("id") else []
        reinstall = ["display.reinstall_monitor"] if monitor.get("id") else []
        if no_effect:
            # Windows' level moves but the panel ignores it: the level itself is not the problem,
            # so go straight to the monitor and graphics drivers, judged by the person watching.
            title = f"Windows changes the brightness level ({cur}%), but the screen does not respond"
            detail = ("Windows accepts brightness changes, yet the panel stays the same. This is caused by the monitor "
                      "or graphics driver. The doctor reinstalls the monitor device, restarts the graphics driver and, "
                      "if needed, reinstalls the graphics driver; after each step it dims and brightens the screen and "
                      "asks you whether you saw it change.")
            repairs = reinstall + ["display.reset_graphics"] + driver
        else:
            title = f"Screen brightness is stuck at {cur}%"
            detail = ("The built-in screen supports software brightness control. The doctor sets the level directly "
                      "through the display driver, saves it in the power plan so it stays, and then dims and brightens "
                      "the screen so you can confirm it really changes. If not, the monitor and graphics drivers are "
                      "reinstalled.")
            repairs = ["display.set_brightness"] + reinstall + driver
        out.append(Finding(
            id="display.brightness_control", category=CATEGORY, severity="info", confidence=0.95,
            title=title, detail=detail, repairs=repairs,
            params={"_choices": {"level": _level_choices(cur)}, "instance_id": gpu.get("id"),
                    "monitor_id": monitor.get("id"), "_key": "brightness"},
            evidence=data, symptoms=["brightness_stuck", "brightness_no_effect"],
            user_check={"script": BLINK_PANEL, "watch": SCREEN_TEST_WATCH, "question": SCREEN_TEST_QUESTION},
            advice="If the brightness keys (Fn + F-keys) still do nothing afterwards, install the hotkey/keyboard "
                   "utility from the computer maker's support site."))
    elif external:
        cur = int(num(external[0].get("current")))
        out.append(Finding(
            id="display.brightness_external", category=CATEGORY, severity="info", confidence=0.9,
            title=f"External monitor brightness can be set from Windows (now {cur}%)",
            detail="Windows' brightness slider does not control external monitors, but "
                   f"{', '.join(e.get('name') or 'the monitor' for e in external[:3])} accepts brightness commands over "
                   "the cable (DDC/CI). The doctor can set it directly.",
            repairs=["display.set_external_brightness"], params={"_choices": {"level": _level_choices(cur)}, "_key": "ext_brightness"},
            evidence=data, symptoms=["brightness_stuck", "brightness_no_effect"],
            user_check={"script": BLINK_EXTERNAL, "watch": SCREEN_TEST_WATCH, "question": SCREEN_TEST_QUESTION}))
    else:
        laptop = bool(data.get("battery"))
        out.append(Finding(
            id="display.brightness_unsupported", category=CATEGORY, severity="info", confidence=0.85, hardware=not laptop,
            title="Windows cannot control this screen's brightness",
            detail=("This laptop's screen does not offer brightness control to Windows, which almost always means the "
                    "graphics driver is missing or broken." if laptop else
                    "External monitors normally set their brightness with their own buttons, and this one does not accept "
                    "brightness commands from Windows."),
            repairs=["driver.windows_update"] if laptop and gpu.get("id") else [],
            params={"instance_id": gpu.get("id"), "_key": "brightness_unsupported"}, evidence=data,
            symptoms=["brightness_stuck", "brightness_no_effect"],
            advice=("If Windows Update has no driver, install the graphics driver from the laptop maker's support site." if laptop else
                    "Use the buttons on the monitor. To let Windows control it, turn on 'DDC/CI' in the monitor's on-screen menu, "
                    "then run the diagnosis again.")))
    return out


def _verify_brightness(results, params, output=None):
    level = int(num(params.get("level")))
    now = [int(num(v)) for v in as_list((output or {}).get("now"))]
    data = results.get("display.brightness") or {}
    now += [int(num(p.get("current"))) for p in as_list(data.get("panels"))]
    if now and any(abs(v - level) <= 10 for v in now):
        return OUTCOME_RESOLVED, f"Brightness is now {now[0]}% - the display driver accepted the change (confirmed)."
    if now:
        return OUTCOME_FAILED, f"The display driver ignored the change: brightness is still {now[0]}%."
    return OUTCOME_FAILED, "The brightness could not be read back."


def _verify_external(results, params, output=None):
    level = int(num(params.get("level")))
    mons = [m for m in as_list((output or {}).get("monitors")) if m.get("supported")]
    ok = [m for m in mons if m.get("ok") and abs(int(num(m.get("current"))) - level) <= 10]
    if ok and len(ok) == len(mons):
        return OUTCOME_RESOLVED, f"Monitor brightness is now {ok[0].get('current')}% (confirmed by the monitor)."
    if ok:
        return OUTCOME_PARTIAL, f"{len(ok)} of {len(mons)} monitor(s) changed brightness."
    return OUTCOME_FAILED, "The monitor did not accept the brightness command."


def _valid_level(params):
    try:
        return 0 <= int(params.get("level")) <= 100
    except (TypeError, ValueError):
        return False


BRIGHTNESS_REPAIRS = [
    Repair("display.set_brightness", "Set the screen brightness",
           "Sets the brightness directly through the display driver, stores it in the power plan so it stays, and "
           "reads it back. The previous level is saved.", CATEGORY,
           PLAN_VALUES_LIB + r"""
$level = [int]$P.level
$ms = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop)
if ($ms.Count -eq 0) { throw 'The display driver does not offer brightness control.' }
foreach ($m in $ms) { [void](Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{ Timeout = [uint32]1; Brightness = [byte]$level } -ErrorAction Stop) }
Set-AicdPlanValue '""" + VIDEOLEVEL + r"""' $level $level
Start-Sleep -Seconds 2
$now = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction Stop | ForEach-Object { [int]$_.CurrentBrightness })
@{ requested = $level; now = $now }
""", risk=RISK_SAFE, validate=_valid_level, verify=_verify_brightness, verify_checks=("display.brightness",),
           choice={"param": "level", "prompt": "Which brightness do you want?", "multiple": False},
           backup_script=PLAN_VALUES_LIB + r"""
$cur = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness -ErrorAction SilentlyContinue | ForEach-Object { [int]$_.CurrentBrightness })
$plan = Get-AicdPlanValue '""" + VIDEOLEVEL + r"""'
@{ current = $(if ($cur.Count) { $cur[0] } else { $null }); ac = $plan.ac; dc = $plan.dc }
""", rollback_script=PLAN_VALUES_LIB + r"""
if ($null -ne $B.current) {
    foreach ($m in @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction SilentlyContinue)) {
        [void](Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{ Timeout = [uint32]1; Brightness = [byte][int]$B.current })
    }
}
Set-AicdPlanValue '""" + VIDEOLEVEL + r"""' $B.ac $B.dc
@{ restored = $true }
"""),
    Repair("display.reinstall_monitor", "Reinstall the monitor device",
           "Removes the screen's entry from Device Manager and scans for hardware, so Windows sets it up again with a "
           "fresh driver. The screen may flicker for a moment; nothing else is changed.", CATEGORY, r"""
$id = [string]$P.monitor_id
if ($id -notmatch '^DISPLAY\\') { throw 'Only monitor devices can be reinstalled here.' }
$r = Get-AicdNative 'pnputil.exe' @('/remove-device', $id)
Start-Sleep -Seconds 2
[void](Get-AicdNative 'pnputil.exe' @('/scan-devices'))
Start-Sleep -Seconds 6
$back = @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Monitor'" -ErrorAction SilentlyContinue | Where-Object { [int]$_.ConfigManagerErrorCode -eq 0 })
if ($back.Count -eq 0) { throw 'The monitor has not reappeared yet. Restart the computer to finish setting it up.' }
@{ removed = $r.code; monitors = $back.Count }
""", risk=RISK_MODERATE, admin=True, timeout=120,
           validate=lambda p: str(p.get("monitor_id") or "").upper().startswith("DISPLAY\\")),
    Repair("display.set_external_brightness", "Set the external monitor brightness",
           "Sends the brightness level to the monitor over its cable (DDC/CI) and reads it back.", CATEGORY,
           LOAD_DDC + r"""
$res = @([Aicd.Ddc]::SetAll([int]$P.level) | ForEach-Object { [pscustomobject]@{ name = $_.Name; supported = $_.Supported; ok = $_.Ok; current = $_.Current } })
@{ monitors = $res }
""", risk=RISK_SAFE, validate=_valid_level, verify=_verify_external,
           choice={"param": "level", "prompt": "Which brightness do you want?", "multiple": False}),
    Repair("display.adaptive_brightness_off", "Turn off adaptive brightness",
           "Stops Windows from changing the brightness automatically, so the level you choose stays. Can be undone.",
           CATEGORY, PLAN_VALUES_LIB + "Set-AicdPlanValue '" + ADAPTBRIGHT + "' 0 0\n@{ done = $true }\n",
           risk=RISK_SAFE, verify_checks=("display.brightness",),
           backup_script=PLAN_VALUES_LIB + "$v = Get-AicdPlanValue '" + ADAPTBRIGHT + "'\n@{ ac = $v.ac; dc = $v.dc }\n",
           rollback_script=PLAN_VALUES_LIB + "Set-AicdPlanValue '" + ADAPTBRIGHT + "' $B.ac $B.dc\n@{ restored = $true }\n"),
]


CHECKS = [
    Check("display.modes", "Screen resolution and monitors", CATEGORY, MODES_SCRIPT, _analyze_modes, symptoms=SYM),
    Check("display.adapters", "Graphics adapter and driver", CATEGORY, ADAPTERS_SCRIPT, _analyze_adapters,
          symptoms=SYM + ("app_crash", "bsod")),
    Check("display.colour", "Colour filters and contrast", CATEGORY, COLOUR_SCRIPT, _analyze_colour,
          symptoms=("display_colours",)),
    Check("display.brightness", "Screen brightness control", CATEGORY, BRIGHTNESS_SCRIPT, _analyze_brightness,
          timeout=60, symptoms=BRIGHT_SYM),
]

REPAIRS = [
    Repair("display.set_resolution", "Set the recommended resolution",
           "Changes the screen to its native resolution and refresh rate. The previous setting is saved.", CATEGORY,
           LOAD_DISPLAY + r"""
$r = [Aicd.Displays]::SetMode([string]$P.device, [int]$P.width, [int]$P.height, [int]$P.hz)
if ($r -ne 0 -and $r -ne 1) { $r = [Aicd.Displays]::SetMode([string]$P.device, [int]$P.width, [int]$P.height, 0) }
if ($r -ne 0 -and $r -ne 1) { throw "The display rejected the mode (code $r)." }
Start-Sleep -Seconds 2
@{ result = $r }
""", risk=RISK_MODERATE,
           backup_script=LOAD_DISPLAY + r"""
$cur = [Aicd.Displays]::List() | Where-Object { $_.Device -eq [string]$P.device } | Select-Object -First 1
@{ width = $cur.Width; height = $cur.Height; hz = $cur.Hz }
""",
           rollback_script=LOAD_DISPLAY + r"""
[void][Aicd.Displays]::SetMode([string]$P.device, [int]$B.width, [int]$B.height, [int]$B.hz)
@{ restored = $true }
"""),
    Repair("display.color_filter_off", "Turn off the colour filter",
           "Switches off the accessibility colour filter.", CATEGORY,
           LOAD_DISPLAY + r"""
$p = 'HKCU:\Software\Microsoft\ColorFiltering'
$oldHotkey = (Get-ItemProperty -Path $p -Name HotkeyEnabled -ErrorAction SilentlyContinue).HotkeyEnabled
Set-ItemProperty -Path $p -Name HotkeyEnabled -Value 1 -Type DWord
Start-Sleep -Milliseconds 400
[Aicd.Displays]::ToggleColorFilterHotkey()
Start-Sleep -Seconds 2
$active = (Get-ItemProperty -Path $p -Name Active).Active
$signout = $false
if ($active -ne 0) { Set-ItemProperty -Path $p -Name Active -Value 0 -Type DWord; $signout = $true }
if ($null -ne $oldHotkey) { Set-ItemProperty -Path $p -Name HotkeyEnabled -Value $oldHotkey -Type DWord }
@{ signout = $signout }
""", risk=RISK_SAFE, verify=_verify_filter, verify_checks=("display.colour",)),
    Repair("display.high_contrast_off", "Turn off high contrast", "Switches back to the normal colour theme.", CATEGORY,
           LOAD_DISPLAY + "@{ ok = [Aicd.Displays]::SetHighContrast($false) }", risk=RISK_SAFE,
           rollback_script=LOAD_DISPLAY + "@{ ok = [Aicd.Displays]::SetHighContrast($true) }"),
    Repair("display.close_magnifier", "Close Magnifier", "Closes the Magnifier that is inverting colours.", CATEGORY,
           "Stop-Process -Name Magnify -ErrorAction SilentlyContinue\nStart-Sleep -Seconds 1\n@{ ok = $true }", risk=RISK_SAFE),
    Repair("display.extend", "Extend the desktop to all monitors",
           "Switches projection mode to 'Extend' so every connected monitor shows part of the desktop.", CATEGORY,
           "$r = Get-AicdNative \"$env:SystemRoot\\System32\\DisplaySwitch.exe\" @('/extend')\nStart-Sleep -Seconds 5\n@{ code = $r.code }",
           risk=RISK_MODERATE),
    Repair("display.reset_graphics", "Restart the graphics driver",
           "Restarts the graphics driver (Win+Ctrl+Shift+B). The screen goes black for a second; programs stay open.",
           CATEGORY, LOAD_DISPLAY + "[Aicd.Displays]::ResetGraphicsHotkey()\nStart-Sleep -Seconds 4\n@{ ok = $true }",
           risk=RISK_MODERATE),
] + BRIGHTNESS_REPAIRS
