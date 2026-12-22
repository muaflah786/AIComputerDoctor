"""Keyboard, mouse and touchpad: device errors and accessibility settings that break input."""
from __future__ import annotations

from ..core.models import RISK_SAFE, Check, Finding, Repair
from .common import as_list, device_finding, device_problems_script

CATEGORY = "input"
SYM = ("keyboard_problem", "mouse_problem")

INPUT_API_CS = r"""
using System;
using System.Runtime.InteropServices;
namespace Aicd {
  public static class InputSettings {
    [StructLayout(LayoutKind.Sequential)] public struct FILTERKEYS { public uint cbSize, dwFlags, iWaitMSec, iDelayMSec, iRepeatMSec, iBounceMSec; }
    [StructLayout(LayoutKind.Sequential)] public struct STICKYKEYS { public uint cbSize, dwFlags; }
    [DllImport("user32.dll", SetLastError = true)] static extern bool SystemParametersInfo(uint a, uint b, ref FILTERKEYS p, uint w);
    [DllImport("user32.dll", SetLastError = true)] static extern bool SystemParametersInfo(uint a, uint b, ref STICKYKEYS p, uint w);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int i);
    [DllImport("user32.dll")] static extern bool SwapMouseButton(bool swap);
    public static uint FilterFlags() { var f = new FILTERKEYS(); f.cbSize = (uint)Marshal.SizeOf(f); SystemParametersInfo(0x0032, f.cbSize, ref f, 0); return f.dwFlags; }
    public static uint StickyFlags() { var s = new STICKYKEYS(); s.cbSize = (uint)Marshal.SizeOf(s); SystemParametersInfo(0x003A, s.cbSize, ref s, 0); return s.dwFlags; }
    public static bool SetFilterOn(bool on) { var f = new FILTERKEYS(); f.cbSize = (uint)Marshal.SizeOf(f); SystemParametersInfo(0x0032, f.cbSize, ref f, 0); if (on) f.dwFlags |= 1; else f.dwFlags &= ~1u; return SystemParametersInfo(0x0033, f.cbSize, ref f, 3); }
    public static bool SetStickyOn(bool on) { var s = new STICKYKEYS(); s.cbSize = (uint)Marshal.SizeOf(s); SystemParametersInfo(0x003A, s.cbSize, ref s, 0); if (on) s.dwFlags |= 1; else s.dwFlags &= ~1u; return SystemParametersInfo(0x003B, s.cbSize, ref s, 3); }
    public static bool Swapped() { return GetSystemMetrics(23) != 0; }
    public static void Unswap() { SwapMouseButton(false); }
    public static void Swap() { SwapMouseButton(true); }
  }
}
"""
LOAD_INPUT = "if (-not ('Aicd.InputSettings' -as [type])) { Add-Type -TypeDefinition @'\n" + INPUT_API_CS + "\n'@ }\n"

ACCESSIBILITY_SCRIPT = LOAD_INPUT + r"""
$tp = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad\Status' -ErrorAction SilentlyContinue
$tpEnabled = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad' -Name Enabled -ErrorAction SilentlyContinue
$langs = @()
try { $langs = @(Get-WinUserLanguageList | ForEach-Object { $_.LanguageTag + ' ' + (($_.InputMethodTips) -join ',') }) } catch { }
@{ filter_flags = [Aicd.InputSettings]::FilterFlags(); sticky_flags = [Aicd.InputSettings]::StickyFlags();
   mouse_swapped = [Aicd.InputSettings]::Swapped(); touchpad_enabled = $(if ($tpEnabled) { [int]$tpEnabled.Enabled } else { $null });
   layouts = $langs }
"""


def _analyze_devices(data, ctx):
    from ..nlp.classifier import load_kb
    kb = load_kb()
    out = [device_finding(d, CATEGORY, list(SYM), kb, confidence=0.88, what="input device")
           for d in as_list((data or {}).get("problems"))]
    devs = as_list((data or {}).get("devices"))
    if data is not None:
        kbd = [d for d in devs if d.get("cls") == "Keyboard"]
        mice = [d for d in devs if d.get("cls") == "Mouse"]
        if not kbd and "keyboard_problem" in ctx.symptoms:
            out.append(Finding(id="input.no_keyboard", category=CATEGORY, severity="critical", confidence=0.8,
                               title="No keyboard is detected", detail="Windows does not see any keyboard.",
                               repairs=["device.rescan"], symptoms=["keyboard_problem"], hardware=True,
                               advice="Reconnect the keyboard (another USB port), replace batteries, or re-pair it if wireless."))
        if not mice and "mouse_problem" in ctx.symptoms:
            out.append(Finding(id="input.no_mouse", category=CATEGORY, severity="critical", confidence=0.8,
                               title="No mouse or touchpad is detected", detail="Windows does not see any pointing device.",
                               repairs=["device.rescan"], symptoms=["mouse_problem"], hardware=True,
                               advice="Reconnect the mouse (another USB port), replace batteries, or re-pair it if wireless. "
                                      "On laptops, check the touchpad function key (often Fn+F5–F9)."))
    return out


def _analyze_accessibility(data, ctx):
    if not data:
        return []
    out = []
    if int(data.get("filter_flags") or 0) & 1:
        out.append(Finding(
            id="input.filter_keys", category=CATEGORY, severity="critical", confidence=0.92,
            title="Filter Keys is turned on",
            detail="Filter Keys ignores short or repeated key presses, which makes the keyboard seem broken or slow.",
            repairs=["input.disable_filter_keys"], params={"_key": "filter"}, evidence=data, symptoms=["keyboard_problem"]))
    if int(data.get("sticky_flags") or 0) & 1 and "keyboard_problem" in ctx.symptoms:
        out.append(Finding(
            id="input.sticky_keys", category=CATEGORY, severity="warning", confidence=0.7,
            title="Sticky Keys is turned on",
            detail="Sticky Keys keeps Shift, Ctrl and Alt pressed after you release them, causing unexpected key combinations.",
            repairs=["input.disable_sticky_keys"], params={"_key": "sticky"}, evidence=data, symptoms=["keyboard_problem"]))
    if data.get("mouse_swapped"):
        out.append(Finding(
            id="input.mouse_swapped", category=CATEGORY, severity="warning", confidence=0.85,
            title="The left and right mouse buttons are swapped",
            detail="The primary mouse button is set to the right button.",
            repairs=["input.unswap_mouse"], params={"_key": "swap"}, evidence=data, symptoms=["mouse_problem"]))
    if data.get("touchpad_enabled") == 0 and "mouse_problem" in ctx.symptoms:
        out.append(Finding(
            id="input.touchpad_off", category=CATEGORY, severity="warning", confidence=0.8,
            title="The touchpad is switched off in Settings",
            detail="Windows Settings has the touchpad disabled.", params={"_key": "touchpad"}, symptoms=["mouse_problem"],
            advice="Open Settings > Bluetooth & devices > Touchpad and switch it on (or press the touchpad key, often Fn+F5–F9)."))
    layouts = as_list(data.get("layouts"))
    if len(layouts) > 1 and "keyboard_problem" in ctx.symptoms and "keyboard_wrong_letters" not in ctx.symptoms and any(
            w in (ctx.text or "").lower() for w in ("wrong", "typ", "character", "language", "layout", "symbol")):
        out.append(Finding(
            id="input.multiple_layouts", category=CATEGORY, severity="info", confidence=0.4,
            title="Several keyboard layouts are installed",
            detail=f"Installed: {', '.join(layouts[:4])}. Pressing Win+Space or Alt+Shift switches layout and makes keys type wrong characters.",
            params={"_key": "layouts"}, symptoms=["keyboard_problem"],
            advice="Press Win+Space to switch back to your normal layout, or remove unused layouts in Settings > Time & language."))
    return out


CHECKS = [
    Check("input.devices", "Keyboards, mice and touchpads", CATEGORY,
          device_problems_script(["Keyboard", "Mouse", "HIDClass"]), _analyze_devices, symptoms=SYM),
    Check("input.accessibility", "Keyboard and mouse settings", CATEGORY, ACCESSIBILITY_SCRIPT, _analyze_accessibility,
          symptoms=SYM),
]

REPAIRS = [
    Repair("input.disable_filter_keys", "Turn off Filter Keys", "Switches off Filter Keys so every key press registers.",
           CATEGORY, LOAD_INPUT + "@{ ok = [Aicd.InputSettings]::SetFilterOn($false) }", risk=RISK_SAFE,
           rollback_script=LOAD_INPUT + "@{ ok = [Aicd.InputSettings]::SetFilterOn($true) }"),
    Repair("input.disable_sticky_keys", "Turn off Sticky Keys", "Switches off Sticky Keys.",
           CATEGORY, LOAD_INPUT + "@{ ok = [Aicd.InputSettings]::SetStickyOn($false) }", risk=RISK_SAFE,
           rollback_script=LOAD_INPUT + "@{ ok = [Aicd.InputSettings]::SetStickyOn($true) }"),
    Repair("input.unswap_mouse", "Make the left button the primary button", "Restores normal left/right mouse buttons.",
           CATEGORY, LOAD_INPUT + "[Aicd.InputSettings]::Unswap()\n"
           "Set-ItemProperty -Path 'HKCU:\\Control Panel\\Mouse' -Name SwapMouseButtons -Value '0'\n@{ ok = $true }",
           risk=RISK_SAFE,
           rollback_script=LOAD_INPUT + "[Aicd.InputSettings]::Swap()\n"
           "Set-ItemProperty -Path 'HKCU:\\Control Panel\\Mouse' -Name SwapMouseButtons -Value '1'\n@{ restored = $true }"),
]
