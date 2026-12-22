"""Independent repair verification.

A repair is only reported as fixed when evidence that does NOT come from the check that found the problem
says so. Re-reading the same setting proves the setting changed, not that the problem is gone.

Independent evidence, in order of preference:
  1. a functional probe: the thing the person needs works (a web page opens, sound flows to the speaker,
     the device reports no problem through a different Windows API, a service stays running);
  2. a repair whose own verification already measures the real result with a different tool
     (Windows Update search succeeds, Defender scan result, files confirmed on disk, free space measured);
  3. the person confirms the visible result ("Is the problem gone now?").
Without any of these the outcome is "unverified", which is never counted or shown as a success.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..core.models import Finding, Repair

# Repairs whose own `verify` function measures the real result with a different tool or data source.
SELF_VERIFYING = {
    "update.reset_components": "a real Windows Update search",
    "sys.sfc": "System File Checker's own scan result",
    "sys.dism": "DISM's component store health check",
    "sys.restore_point": "the restore point list",
    "security.quick_scan": "Microsoft Defender's scan result",
    "security.full_scan": "Microsoft Defender's scan result",
    "security.scan_file": "Microsoft Defender's scan result",
    "recovery.restore_recycle": "the restored files found on disk",
    "recovery.copy_previous_versions": "the recovered files found on disk",
    "recovery.copy_unsaved": "the recovered files found on disk",
    "display.set_external_brightness": "the monitor's own reply",
    "storage.clean_temp": "measured free space",
    "storage.clean_system": "measured free space",
    "storage.empty_recycle_bin": "measured free space",
    "storage.component_cleanup": "measured free space",
    "storage.scan_volume": "the file system scan result",
}

NETWORK_PROBE = r"""
$res = @{ dns = $false; https = $false; status = 0; detail = ''; tries = 0 }
for ($i = 0; $i -lt 3 -and -not $res.https; $i++) {
    $res.tries = $i + 1
    if ($i -gt 0) { Start-Sleep -Seconds 4 }
    try { $a = [System.Net.Dns]::GetHostAddresses('www.microsoft.com'); $res.dns = ($a.Count -gt 0) }
    catch { $res.dns = $false; $res.detail = 'Name lookup failed: ' + $_.Exception.Message; continue }
    foreach ($page in 'https://www.microsoft.com/', 'https://learn.microsoft.com/en-us/') {   # one site may refuse some networks
    if ($res.https) { break }
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $q = [Net.HttpWebRequest]::Create($page)
        $q.Method = 'HEAD'; $q.Timeout = 8000; $q.AllowAutoRedirect = $true
        $r = $q.GetResponse(); $res.status = [int]$r.StatusCode; $r.Close()
        $res.https = ($res.status -ge 200 -and $res.status -lt 400)
        if (-not $res.https) { $res.detail = "The web page answered with error $($res.status)." }
    } catch [Net.WebException] {
        if ($_.Exception.Response) { $res.status = [int]$_.Exception.Response.StatusCode; $res.detail = "The web page answered with error $($res.status) (a proxy, filter or sign-in page may be in the way)." }
        else { $res.detail = 'Secure web request failed: ' + $_.Exception.Message }
    } catch { $res.detail = 'Secure web request failed: ' + $_.Exception.Message }
    }
}
if ($res.https) { $res.detail = '' }
$res
"""

SERVICE_PROBE = r"""
Add-Type -AssemblyName System.ServiceProcess
$s = New-Object System.ServiceProcess.ServiceController([string]$P.name)
$samples = @()
foreach ($wait in 4, 4) { Start-Sleep -Seconds $wait; $s.Refresh(); $samples += [string]$s.Status }
@{ samples = $samples }
"""

DEVICE_PROBE = r"""
Start-Sleep -Seconds 3
$id = [string]$P.instance_id
$code = $null; $status = ''
try { $code = [int](Get-PnpDeviceProperty -InstanceId $id -KeyName 'DEVPKEY_Device_ProblemCode' -ErrorAction Stop).Data } catch { }
try { $status = [string](Get-PnpDevice -InstanceId $id -ErrorAction Stop).Status } catch { }
@{ code = $code; status = $status }
"""

# Plays a short quiet tone on the default speaker and measures the audio level that reaches that device.
AUDIO_PROBE = r"""
Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
namespace AicdProbe {
  [ComImport, Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioMeterInformation { int GetPeakValue(out float peak); }
  [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume {
    int a(); int b(); int c(); int d(); int e(); int f(); int g(); int h(); int i(); int j(); int k();
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid ctx); int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
  }
  [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice {
    int Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o);
    int OpenPropertyStore(int access, out IntPtr store);
    int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetState(out int state);
  }
  [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator {
    int EnumAudioEndpoints(int flow, int mask, out IntPtr c);
    int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice d);
  }
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
  public static class Meter {
    static IMMDevice dev;
    static IAudioMeterInformation meter;
    public static string Open() {
      IMMDeviceEnumerator en = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
      en.GetDefaultAudioEndpoint(0, 1, out dev);
      string id; dev.GetId(out id);
      Guid iid = new Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"); object o;
      dev.Activate(ref iid, 23, IntPtr.Zero, out o); meter = (IAudioMeterInformation)o;
      return id;
    }
    public static float Peak() { float p; meter.GetPeakValue(out p); return p; }
    public static bool Muted() {
      Guid iid = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A"); object o;
      dev.Activate(ref iid, 23, IntPtr.Zero, out o); bool m; ((IAudioEndpointVolume)o).GetMute(out m); return m;
    }
  }
}
"@
$id = [AicdProbe.Meter]::Open()
# 1.5 s, 440 Hz sine at 20% volume, 16-bit mono PCM
$rate = 44100; $n = [int]($rate * 1.5); $ms = New-Object IO.MemoryStream; $w = New-Object IO.BinaryWriter($ms)
$w.Write([Text.Encoding]::ASCII.GetBytes('RIFF')); $w.Write([int](36 + $n * 2)); $w.Write([Text.Encoding]::ASCII.GetBytes('WAVEfmt '))
$w.Write([int]16); $w.Write([int16]1); $w.Write([int16]1); $w.Write([int]$rate); $w.Write([int]($rate * 2)); $w.Write([int16]2); $w.Write([int16]16)
$w.Write([Text.Encoding]::ASCII.GetBytes('data')); $w.Write([int]($n * 2))
for ($i = 0; $i -lt $n; $i++) { $w.Write([int16](6500 * [Math]::Sin(2 * [Math]::PI * 440 * $i / $rate))) }
$w.Flush(); $ms.Position = 0
$before = 0.0; for ($i = 0; $i -lt 5; $i++) { $before = [Math]::Max($before, [AicdProbe.Meter]::Peak()); Start-Sleep -Milliseconds 40 }
$player = New-Object System.Media.SoundPlayer($ms); $player.Play()
$during = 0.0; for ($i = 0; $i -lt 25; $i++) { Start-Sleep -Milliseconds 50; $during = [Math]::Max($during, [AicdProbe.Meter]::Peak()) }
$player.Stop()
@{ endpoint = $id; before = [double]$before; during = [double]$during; muted = [AicdProbe.Meter]::Muted() }
"""


@dataclass
class Probe:
    name: str                      # shown to the person: what was tested
    script: str
    judge: Callable[[Any, dict], tuple[Optional[bool], str]]   # -> (passed? None = could not judge, message)
    applies: Callable[[Finding, Repair, dict], bool]
    timeout: int = 60


def _judge_network(data, params):
    d = data or {}
    if d.get("https"):
        return True, "A secure web page (www.microsoft.com) opened."
    if not d.get("dns"):
        return False, d.get("detail") or "Website names still cannot be looked up."
    return False, d.get("detail") or "Website names work, but a secure web page still does not open."


def _judge_service(data, params):
    samples = [str(s) for s in (data or {}).get("samples") or []]
    if not samples:
        return None, "The service state could not be read."
    if all(s == "Running" for s in samples):
        return True, f"The {params.get('name')} service is still running 8 seconds later."
    return False, f"The {params.get('name')} service did not stay running ({' → '.join(samples)})."


def _judge_device(data, params):
    d = data or {}
    if d.get("code") is None and not d.get("status"):
        return None, "The device could not be read through Windows' device API."
    if d.get("code") in (0, None) and str(d.get("status")).upper() == "OK":
        return True, "Windows' device API reports the device working with no problem code."
    return False, f"The device still reports a problem (code {d.get('code')}, status {d.get('status') or 'unknown'})."


def _judge_audio(data, params):
    d = data or {}
    target = params.get("endpoint_id")
    if target and d.get("endpoint") and str(d.get("endpoint")).lower() != str(target).lower():
        return None, "The repaired device is not the default speaker, so the test tone could not be measured on it."
    during, before = float(d.get("during") or 0), float(d.get("before") or 0)
    if d.get("muted"):
        return False, "The speaker is still muted."
    if during >= 0.01 and during > before + 0.005:
        return True, "A short test tone was played and sound was measured reaching the speaker."
    return False, "A test tone was played but no sound reached the speaker."


PROBES: dict[str, Probe] = {}
for _rid in ("net.enable_adapter", "net.restart_adapter", "net.renew_ip", "net.flush_dns", "net.set_public_dns",
             "net.disable_proxy", "net.wifi_connect"):
    PROBES[_rid] = Probe("Opening a secure web page", NETWORK_PROBE, _judge_network,
                         lambda f, r, p: f.category == "network", timeout=60)
for _rid in ("service.start", "service.restart"):
    PROBES[_rid] = Probe("Checking the service stays running", SERVICE_PROBE, _judge_service,
                         lambda f, r, p: bool(p.get("name")), timeout=30)
for _rid in ("device.enable", "device.restart", "driver.windows_update", "driver.rollback"):
    PROBES[_rid] = Probe("Asking Windows' device API", DEVICE_PROBE, _judge_device,
                         lambda f, r, p: bool(p.get("instance_id")) and bool(p.get("code")), timeout=30)
for _rid in ("audio.unmute", "audio.set_volume", "audio.enable_endpoint", "audio.set_default"):
    PROBES[_rid] = Probe("Playing a short test tone", AUDIO_PROBE, _judge_audio,
                         lambda f, r, p: str(p.get("flow", "render")).lower() != "capture", timeout=40)


def probe_for(f: Finding, repair: Repair, params: dict) -> Optional[Probe]:
    p = PROBES.get(repair.id)
    if p and p.applies(f, repair, params):
        return p
    return None


def method(f: Finding, repair: Repair, params: dict) -> str:
    """How the result will be confirmed, in plain words (shown before the repair runs)."""
    p = probe_for(f, repair, params)
    if p:
        return f"An independent test afterwards: {p.name.lower()}."
    if f.user_check:
        return "You will be shown the effect and asked whether it worked."
    if repair.id in SELF_VERIFYING:
        return f"Confirmed by {SELF_VERIFYING[repair.id]}."
    return "The problem is checked again, and you will be asked whether it is really gone."
