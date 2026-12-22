"""Audio: speakers, microphones, headphones, default devices, audio services and drivers."""
from __future__ import annotations

from ..core.models import RISK_SAFE, Check, Finding, Repair
from .common import analyze_services, as_list, device_finding, device_problems_script, num, services_script

CATEGORY = "audio"

# Core Audio interop (Windows Multimedia Device API). Compiled at run time by Add-Type.
CORE_AUDIO_CS = r"""
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
namespace Aicd {
  [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr p); int UnregisterControlChangeNotify(IntPtr p);
    int GetChannelCount(out uint n);
    int SetMasterVolumeLevel(float db, ref Guid ctx); int SetMasterVolumeLevelScalar(float level, ref Guid ctx);
    int GetMasterVolumeLevel(out float db); int GetMasterVolumeLevelScalar(out float level);
    int SetChannelVolumeLevel(uint ch, float db, ref Guid ctx); int SetChannelVolumeLevelScalar(uint ch, float level, ref Guid ctx);
    int GetChannelVolumeLevel(uint ch, out float db); int GetChannelVolumeLevelScalar(uint ch, out float level);
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, ref Guid ctx); int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
  }
  [StructLayout(LayoutKind.Sequential)] struct PropertyKey { public Guid fmtid; public int pid; }
  [StructLayout(LayoutKind.Explicit)] struct PropVariant {
    [FieldOffset(0)] public short vt; [FieldOffset(8)] public IntPtr p; [FieldOffset(16)] public IntPtr p2;
  }
  [ComImport, Guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPropertyStore {
    int GetCount(out int c); int GetAt(int i, out PropertyKey k); int GetValue(ref PropertyKey k, out PropVariant v);
    int SetValue(ref PropertyKey k, ref PropVariant v); int Commit();
  }
  [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice {
    int Activate(ref Guid iid, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o);
    int OpenPropertyStore(int access, out IPropertyStore store);
    int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
    int GetState(out int state);
  }
  [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceCollection { int GetCount(out int n); int Item(int i, out IMMDevice d); }
  [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator {
    int EnumAudioEndpoints(int flow, int mask, out IMMDeviceCollection c);
    int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice d);
    int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IMMDevice d);
    int RegisterEndpointNotificationCallback(IntPtr p); int UnregisterEndpointNotificationCallback(IntPtr p);
  }
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
  [ComImport, Guid("f8679f50-850a-41cf-9c72-430f290290c8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IPolicyConfig {
    int GetMixFormat(); int GetDeviceFormat(); int ResetDeviceFormat(); int SetDeviceFormat();
    int GetProcessingPeriod(); int SetProcessingPeriod(); int GetShareMode(); int SetShareMode();
    int GetPropertyValue(); int SetPropertyValue();
    int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role);
    int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string id, int visible);
  }
  [ComImport, Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")] class PolicyConfigClient { }

  public class Endpoint {
    public string Id { get; set; } public string Name { get; set; } public string Flow { get; set; }
    public string State { get; set; } public bool IsDefault { get; set; } public bool Muted { get; set; }
    public int Volume { get; set; }
  }

  public static class CoreAudio {
    [DllImport("ole32.dll")] static extern int PropVariantClear(ref PropVariant pv);
    static Guid IID_Vol = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A");
    static IMMDeviceEnumerator Enum() { return (IMMDeviceEnumerator)(new MMDeviceEnumerator()); }
    static string StateName(int s) { switch (s) { case 1: return "Active"; case 2: return "Disabled"; case 4: return "NotPresent"; case 8: return "Unplugged"; default: return "Unknown"; } }
    static string FriendlyName(IMMDevice d) {
      try {
        IPropertyStore st; d.OpenPropertyStore(0, out st);
        PropertyKey k = new PropertyKey(); k.fmtid = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0"); k.pid = 14;
        PropVariant v; st.GetValue(ref k, out v);
        string s = (v.vt == 31) ? Marshal.PtrToStringUni(v.p) : "";
        PropVariantClear(ref v); return s;
      } catch { return ""; }
    }
    static IAudioEndpointVolume Vol(IMMDevice d) {
      object o; Guid g = IID_Vol; int hr = d.Activate(ref g, 23, IntPtr.Zero, out o);
      if (hr != 0) throw new COMException("Activate failed", hr);
      return (IAudioEndpointVolume)o;
    }
    public static List<Endpoint> List() {
      var result = new List<Endpoint>(); var en = Enum();
      for (int flow = 0; flow < 2; flow++) {
        string defId = "";
        try { IMMDevice def; if (en.GetDefaultAudioEndpoint(flow, 1, out def) == 0) def.GetId(out defId); } catch { }
        IMMDeviceCollection col; en.EnumAudioEndpoints(flow, 1 | 2 | 8, out col);
        int n; col.GetCount(out n);
        for (int i = 0; i < n; i++) {
          IMMDevice d; col.Item(i, out d); string id; d.GetId(out id); int st; d.GetState(out st);
          var e = new Endpoint(); e.Id = id; e.Name = FriendlyName(d); e.Flow = flow == 0 ? "Playback" : "Recording";
          e.State = StateName(st); e.IsDefault = (id == defId); e.Volume = -1;
          if (st == 1) { try { var v = Vol(d); bool m; v.GetMute(out m); float l; v.GetMasterVolumeLevelScalar(out l); e.Muted = m; e.Volume = (int)Math.Round(l * 100); } catch { } }
          result.Add(e);
        }
      }
      return result;
    }
    public static void SetMute(string id, bool mute) { IMMDevice d; Marshal.ThrowExceptionForHR(Enum().GetDevice(id, out d)); Guid g = Guid.Empty; Marshal.ThrowExceptionForHR(Vol(d).SetMute(mute, ref g)); }
    public static void SetVolume(string id, int pct) { IMMDevice d; Marshal.ThrowExceptionForHR(Enum().GetDevice(id, out d)); Guid g = Guid.Empty; Marshal.ThrowExceptionForHR(Vol(d).SetMasterVolumeLevelScalar(Math.Max(0, Math.Min(100, pct)) / 100f, ref g)); }
    public static void SetDefault(string id) { var pc = (IPolicyConfig)(new PolicyConfigClient()); for (int r = 0; r < 3; r++) Marshal.ThrowExceptionForHR(pc.SetDefaultEndpoint(id, r)); }
    public static void SetVisible(string id, bool visible) { var pc = (IPolicyConfig)(new PolicyConfigClient()); Marshal.ThrowExceptionForHR(pc.SetEndpointVisibility(id, visible ? 1 : 0)); }
  }
}
"""

LOAD_CORE_AUDIO = "if (-not ('Aicd.CoreAudio' -as [type])) { Add-Type -TypeDefinition @'\n" + CORE_AUDIO_CS + "\n'@ }\n"

ENDPOINTS_SCRIPT = LOAD_CORE_AUDIO + """
$eps = @()
foreach ($e in [Aicd.CoreAudio]::List()) {
    $eps += [pscustomobject]@{ id = $e.Id; name = $e.Name; flow = $e.Flow; state = $e.State; is_default = $e.IsDefault; muted = $e.Muted; volume = $e.Volume }
}
@{ endpoints = $eps }
"""

MIC_PRIVACY_SCRIPT = r"""
$base = 'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone'
$hkcu = (Get-ItemProperty -Path "HKCU:\$base" -Name Value -ErrorAction SilentlyContinue).Value
$hklm = (Get-ItemProperty -Path "HKLM:\$base" -Name Value -ErrorAction SilentlyContinue).Value
$desk = (Get-ItemProperty -Path "HKCU:\$base\NonPackaged" -Name Value -ErrorAction SilentlyContinue).Value
$policy = (Get-ItemProperty -Path 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\AppPrivacy' -Name LetAppsAccessMicrophone -ErrorAction SilentlyContinue).LetAppsAccessMicrophone
@{ user = [string]$hkcu; machine = [string]$hklm; desktop_apps = [string]$desk; policy = $policy }
"""

AUDIO_SYMPTOMS = ("no_sound", "mic_not_working", "headphones_not_detected", "wrong_audio_device", "audio_quality")


def _analyze_services(data, ctx):
    return analyze_services(data, ctx, CATEGORY, ["no_sound", "mic_not_working", "headphones_not_detected"],
                            {"Audiosrv": "Auto", "AudioEndpointBuilder": "Auto"}, confidence=0.97)


def _analyze_endpoints(data, ctx):
    findings: list[Finding] = []
    eps = as_list((data or {}).get("endpoints"))
    for flow, sym in (("Playback", ["no_sound", "headphones_not_detected"]), ("Recording", ["mic_not_working"])):
        items = [e for e in eps if e.get("flow") == flow]
        active = [e for e in items if e.get("state") == "Active"]
        disabled = [e for e in items if e.get("state") == "Disabled"]
        unplugged = [e for e in items if e.get("state") == "Unplugged"]
        noun = "speaker/headphone" if flow == "Playback" else "microphone"
        relevant = bool(set(sym) & ctx.symptoms) or flow == "Playback"
        for e in disabled:
            findings.append(Finding(
                id="audio.endpoint_disabled", category=CATEGORY, severity="critical" if not active else "warning",
                confidence=0.9 if not active else 0.55,
                title=f"The {noun} '{e.get('name')}' is disabled in Sound settings",
                detail=f"Windows has the {flow.lower()} device '{e.get('name')}' switched off, so it cannot be used.",
                repairs=["audio.enable_endpoint"], params={"endpoint_id": e.get("id"), "name": e.get("name"), "_key": e.get("id")},
                evidence=e, symptoms=sym))
        if not active and not disabled and relevant:
            if unplugged:
                names = ", ".join(e.get("name") or "?" for e in unplugged[:3])
                findings.append(Finding(
                    id="audio.unplugged", category=CATEGORY, severity="critical", confidence=0.85,
                    title=f"No {noun} is connected",
                    detail=f"Windows reports these {flow.lower()} devices as unplugged: {names}.",
                    hardware=True, symptoms=sym, params={"flow": flow},
                    advice="Plug the speakers, headphones or microphone in firmly (try another port or jack). If they are "
                           "plugged in and still shown as unplugged, the cable, jack or device may be faulty."))
            else:
                findings.append(Finding(
                    id="audio.no_device", category=CATEGORY, severity="critical", confidence=0.85,
                    title=f"Windows cannot find any {noun}",
                    detail=f"There are no {flow.lower()} devices available. This usually means a missing or failed audio driver.",
                    repairs=["device.rescan", "driver.windows_update"], params={"flow": flow}, symptoms=sym,
                    advice="If this is a desktop without speakers, connect speakers or headphones."))
        for e in active:
            if not e.get("is_default"):
                continue
            if e.get("muted"):
                findings.append(Finding(
                    id="audio.muted", category=CATEGORY, severity="critical", confidence=0.95,
                    title=f"The default {noun} '{e.get('name')}' is muted",
                    detail=f"Windows has muted '{e.get('name')}'.",
                    repairs=["audio.unmute"], params={"endpoint_id": e.get("id"), "name": e.get("name"), "_key": e.get("id")},
                    evidence=e, symptoms=sym))
            vol = int(num(e.get("volume"), -1))
            if 0 <= vol < 8:
                findings.append(Finding(
                    id="audio.volume_low", category=CATEGORY, severity="warning", confidence=0.85,
                    title=f"The volume of '{e.get('name')}' is almost zero ({vol}%)",
                    detail=f"The {noun} volume is set to {vol}%, which is too low to hear.",
                    repairs=["audio.set_volume"], params={"endpoint_id": e.get("id"), "name": e.get("name"), "level": 60, "_key": e.get("id")},
                    evidence=e, symptoms=sym))
        if len(active) > 1 and "wrong_audio_device" in ctx.symptoms | ({"headphones_not_detected"} & ctx.symptoms):
            default = next((e for e in active if e.get("is_default")), None)
            choices = [{"value": e.get("id"), "label": e.get("name") or e.get("id")} for e in active if not e.get("is_default")]
            if choices:
                findings.append(Finding(
                    id="audio.default_device", category=CATEGORY, severity="warning", confidence=0.7,
                    title=f"Sound is going to '{default.get('name') if default else 'another device'}'",
                    detail=f"{len(active)} {noun} devices are connected. Windows is using "
                           f"'{default.get('name') if default else 'none'}' as the default.",
                    repairs=["audio.set_default"],
                    params={"flow": flow, "_choices": {"endpoint_id": choices}, "_key": flow},
                    evidence={"active": [e.get("name") for e in active]}, symptoms=["wrong_audio_device", "headphones_not_detected"]))
    return findings


def _analyze_devices(data, ctx):
    from ..nlp.classifier import load_kb
    kb = load_kb()
    out = []
    for d in as_list((data or {}).get("problems")):
        out.append(device_finding(d, CATEGORY, list(AUDIO_SYMPTOMS), kb, confidence=0.9, what="audio device"))
    devs = as_list((data or {}).get("devices"))
    if not any(d.get("cls") == "MEDIA" for d in devs) and data is not None and ({"no_sound", "mic_not_working"} & ctx.symptoms):
        out.append(Finding(
            id="audio.no_sound_card", category=CATEGORY, severity="critical", confidence=0.8,
            title="No sound hardware was detected",
            detail="Device Manager has no sound controller. The audio driver may be missing or the sound chip disabled in the firmware (BIOS/UEFI).",
            repairs=["device.rescan", "driver.windows_update"], params={}, symptoms=["no_sound", "mic_not_working"],
            advice="If no driver is found, install the audio driver from the computer manufacturer's support website."))
    return out


def _analyze_mic_privacy(data, ctx):
    if not data:
        return []
    out = []
    if str(data.get("policy")) == "2":
        out.append(Finding(
            id="audio.mic_policy_blocked", category=CATEGORY, severity="warning", confidence=0.8,
            title="Microphone access is blocked by a system policy",
            detail="A Group Policy (set by an organisation or a tweaking tool) denies apps access to the microphone.",
            symptoms=["mic_not_working"],
            advice="If this is a work or school computer, ask your IT administrator. Otherwise the policy can be removed in the Group Policy Editor (App Privacy)."))
    if data.get("machine") == "Deny" or data.get("user") == "Deny":
        scope = "machine" if data.get("machine") == "Deny" else "user"
        out.append(Finding(
            id="audio.mic_privacy_blocked", category=CATEGORY, severity="critical", confidence=0.9,
            title="Apps are not allowed to use the microphone",
            detail="Windows privacy settings block microphone access, so apps receive silence.",
            repairs=["audio.allow_microphone"], params={"scope": scope}, symptoms=["mic_not_working"]))
    elif data.get("desktop_apps") == "Deny":
        out.append(Finding(
            id="audio.mic_privacy_desktop", category=CATEGORY, severity="critical", confidence=0.85,
            title="Desktop apps are not allowed to use the microphone",
            detail="'Let desktop apps access your microphone' is switched off, so programs like Zoom, Teams or Discord get no audio.",
            repairs=["audio.allow_microphone"], params={"scope": "desktop"}, symptoms=["mic_not_working"]))
    return out


CHECKS = [
    Check("audio.services", "Windows audio services", CATEGORY,
          services_script(["Audiosrv", "AudioEndpointBuilder"]), _analyze_services, symptoms=AUDIO_SYMPTOMS),
    Check("audio.endpoints", "Speakers, headphones and microphones", CATEGORY, ENDPOINTS_SCRIPT, _analyze_endpoints,
          timeout=60, symptoms=AUDIO_SYMPTOMS),
    Check("audio.devices", "Sound hardware and drivers", CATEGORY,
          device_problems_script(["MEDIA", "AudioEndpoint"]), _analyze_devices, symptoms=AUDIO_SYMPTOMS),
    Check("audio.mic_privacy", "Microphone privacy permissions", CATEGORY, MIC_PRIVACY_SCRIPT, _analyze_mic_privacy,
          symptoms=("mic_not_working",)),
]

REPAIRS = [
    Repair("audio.unmute", "Unmute the audio device", "Turns mute off on the device.", CATEGORY,
           LOAD_CORE_AUDIO + "[Aicd.CoreAudio]::SetMute([string]$P.endpoint_id, $false)\n@{ done = $true }",
           risk=RISK_SAFE, verify_checks=("audio.endpoints",),
           rollback_script=LOAD_CORE_AUDIO + "[Aicd.CoreAudio]::SetMute([string]$P.endpoint_id, $true)\n@{ restored = $true }"),
    Repair("audio.set_volume", "Raise the volume", "Sets the device volume to a normal level (60%).", CATEGORY,
           LOAD_CORE_AUDIO + "[Aicd.CoreAudio]::SetVolume([string]$P.endpoint_id, [int]$P.level)\n@{ done = $true }",
           risk=RISK_SAFE, verify_checks=("audio.endpoints",)),
    Repair("audio.enable_endpoint", "Enable the audio device", "Re-enables the device in Sound settings.", CATEGORY,
           LOAD_CORE_AUDIO + "[Aicd.CoreAudio]::SetVisible([string]$P.endpoint_id, $true)\nStart-Sleep -Seconds 1\n@{ done = $true }",
           risk=RISK_SAFE, verify_checks=("audio.endpoints",),
           rollback_script=LOAD_CORE_AUDIO + "[Aicd.CoreAudio]::SetVisible([string]$P.endpoint_id, $false)\n@{ restored = $true }"),
    Repair("audio.set_default", "Choose the device sound should use",
           "Makes the device you choose the default for sound, communications and apps.", CATEGORY,
           LOAD_CORE_AUDIO + "[Aicd.CoreAudio]::SetDefault([string]$P.endpoint_id)\nStart-Sleep -Seconds 1\n@{ done = $true }",
           risk=RISK_SAFE, verify_checks=("audio.endpoints",),
           choice={"param": "endpoint_id", "prompt": "Which device should Windows use for sound?", "multiple": False},
           backup_script=LOAD_CORE_AUDIO + """
$def = $null
foreach ($e in [Aicd.CoreAudio]::List()) { if ($e.IsDefault -and $e.Flow -eq $P.flow) { $def = $e.Id } }
@{ previous = $def }""",
           rollback_script=LOAD_CORE_AUDIO + "if ($B.previous) { [Aicd.CoreAudio]::SetDefault([string]$B.previous) }\n@{ restored = $true }"),
    Repair("audio.allow_microphone", "Allow apps to use the microphone",
           "Turns on microphone access for apps and desktop apps in Windows privacy settings.", CATEGORY,
           r"""
$base = 'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone'
if ($P.scope -eq 'machine') { Set-ItemProperty -Path "HKLM:\$base" -Name Value -Value 'Allow' -Type String }
if (-not (Test-Path "HKCU:\$base")) { New-Item -Path "HKCU:\$base" -Force | Out-Null }
Set-ItemProperty -Path "HKCU:\$base" -Name Value -Value 'Allow' -Type String
if (-not (Test-Path "HKCU:\$base\NonPackaged")) { New-Item -Path "HKCU:\$base\NonPackaged" -Force | Out-Null }
Set-ItemProperty -Path "HKCU:\$base\NonPackaged" -Name Value -Value 'Allow' -Type String
@{ done = $true }
""", risk=RISK_SAFE, verify_checks=("audio.mic_privacy",), admin_if=lambda p: p.get("scope") == "machine",
           backup_script=MIC_PRIVACY_SCRIPT,
           rollback_script=r"""
$base = 'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone'
if ($B.user) { Set-ItemProperty -Path "HKCU:\$base" -Name Value -Value $B.user -Type String }
if ($B.desktop_apps) { Set-ItemProperty -Path "HKCU:\$base\NonPackaged" -Name Value -Value $B.desktop_apps -Type String }
@{ restored = $true }
"""),
]
