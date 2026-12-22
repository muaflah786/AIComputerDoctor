"""Internet and networking: adapters, Wi-Fi, IP configuration, DNS, proxy and the network stack."""
from __future__ import annotations

from ..core.models import RISK_DISRUPTIVE, RISK_MODERATE, RISK_SAFE, Check, Finding, Repair
from .common import RADIOS_CHECK_SCRIPT, analyze_services, as_list, num, services_script

CATEGORY = "network"
NET_SYMPTOMS = ("no_internet", "wifi_problem", "ethernet_problem", "dns_error", "limited_connectivity", "slow_internet")

ADAPTERS_SCRIPT = r"""
$out = @()
foreach ($a in @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue)) {
    $wifi = ($a.NdisPhysicalMedium -eq 9) -or ($a.InterfaceDescription -match 'Wi-?Fi|Wireless|WLAN|802\.11')
    $out += [pscustomobject]@{ name = $a.Name; desc = $a.InterfaceDescription; status = [string]$a.Status;
        admin = [string]$a.AdminStatus; media = [string]$a.MediaConnectionState; ifindex = $a.ifIndex;
        pnp = [string]$a.PnPDeviceID; wifi = [bool]$wifi; speed = [string]$a.LinkSpeed; virtual = [bool]$a.Virtual }
}
$probs = @()
foreach ($d in @(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='Net'" -ErrorAction SilentlyContinue)) {
    if ($d.ConfigManagerErrorCode -ne 0 -and $d.ConfigManagerErrorCode -ne 45 -and $d.ConfigManagerErrorCode -ne 24 -and $d.Name -notmatch 'WAN Miniport|Virtual|VPN|Kernel Debug|Teredo|6to4|IP-HTTPS') {
        $probs += [pscustomobject]@{ name = [string]$d.Name; id = [string]$d.PNPDeviceID; code = [int]$d.ConfigManagerErrorCode; cls = 'Net' }
    }
}
@{ adapters = $out; problems = $probs }
"""

IPCONFIG_SCRIPT = r"""
$out = @()
# Not Get-NetIPConfiguration: it stops with an error on computers with several virtual adapters.
foreach ($a in @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' } | Sort-Object ifIndex -Unique)) {
    $i = [int]$a.ifIndex
    $if = @(Get-NetIPInterface -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue)
    if ($if.Count -eq 0) { continue }
    $ip4 = @(Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { $_.IPAddress })
    $gw = @(Get-NetRoute -InterfaceIndex $i -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object { $_.NextHop })
    $dns = @(Get-DnsClientServerAddress -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { $_.ServerAddresses })
    $out += [pscustomobject]@{ alias = [string]$a.Name; ifindex = $i; desc = [string]$a.InterfaceDescription;
        ipv4 = $ip4; gateway = $gw; dns = $dns; dhcp = [string]$if[0].Dhcp; virtual = [bool]$a.Virtual }
}
@{ configs = $out }
"""

CONNECTIVITY_SCRIPT = r"""
function Test-Tcp([string]$h, [int]$port, [int]$ms) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $iar = $c.BeginConnect($h, $port, $null, $null); $ok = $iar.AsyncWaitHandle.WaitOne($ms); if ($ok) { $c.EndConnect($iar) }; return [bool]($ok -and $c.Connected) } catch { return $false } finally { $c.Close() }
}
function Test-Ping([string]$h) { try { $p = New-Object System.Net.NetworkInformation.Ping; return ($p.Send($h, 1500).Status -eq 'Success') } catch { return $false } }
$gw = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -ExpandProperty NextHop -Unique)
$gwOk = $null
if ($gw.Count -gt 0 -and $gw[0] -ne '0.0.0.0') { $gwOk = (Test-Ping $gw[0]) -or (Test-Tcp $gw[0] 80 1000) -or (Test-Tcp $gw[0] 443 1000) }
$ipOk = (Test-Ping '1.1.1.1') -or (Test-Ping '8.8.8.8') -or (Test-Tcp '1.1.1.1' 443 2000) -or (Test-Tcp '8.8.8.8' 53 2000)
$dnsOk = $false; $dnsErr = ''
try { $r = [System.Net.Dns]::GetHostAddresses('www.msftconnecttest.com'); $dnsOk = ($r.Count -gt 0) } catch { $dnsErr = $_.Exception.Message }
$publicDnsOk = $false
try { $q = Resolve-DnsName -Name 'www.microsoft.com' -Server '1.1.1.1' -DnsOnly -QuickTimeout -ErrorAction Stop; $publicDnsOk = (@($q).Count -gt 0) } catch { }
$httpOk = $false; $portal = $false
if ($dnsOk) {
    try {
        $w = Invoke-WebRequest -Uri 'http://www.msftconnecttest.com/connecttest.txt' -UseBasicParsing -TimeoutSec 6 -MaximumRedirection 0 -ErrorAction Stop
        $httpOk = ($w.Content -match 'Microsoft Connect Test'); $portal = -not $httpOk
    } catch { if ($_.Exception.Response) { $portal = $true } }
}
@{ gateway = ($gw | Select-Object -First 1); gateway_ok = $gwOk; internet_ip_ok = $ipOk; dns_ok = $dnsOk; dns_error = $dnsErr;
   public_dns_ok = $publicDnsOk; http_ok = $httpOk; captive_portal = $portal }
"""

PROXY_SCRIPT = r"""
$k = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
$enabled = [int]$k.ProxyEnable
$server = [string]$k.ProxyServer
$reach = $null
if ($enabled -eq 1 -and $server) {
    $first = ($server -split ';')[0] -replace '^[a-z]+=', ''
    $parts = $first -split ':'
    $h = $parts[0]; $port = 80; if ($parts.Count -gt 1) { $port = [int]$parts[1] }
    $c = New-Object System.Net.Sockets.TcpClient
    try { $iar = $c.BeginConnect($h, $port, $null, $null); $reach = [bool]($iar.AsyncWaitHandle.WaitOne(2500) -and $c.Connected) } catch { $reach = $false } finally { $c.Close() }
}
@{ enabled = $enabled; server = $server; autoconfig = [string]$k.AutoConfigURL; reachable = $reach }
"""

WIFI_SCRIPT = r"""
$iface = Get-AicdNative 'netsh.exe' @('wlan', 'show', 'interfaces')
$profiles = Get-AicdNative 'netsh.exe' @('wlan', 'show', 'profiles')
$nets = Get-AicdNative 'netsh.exe' @('wlan', 'show', 'networks')
$names = @()
foreach ($line in ($profiles.output -split "`r?`n")) { if ($line -match '^\s+[^:]+\s:\s(.+)$') { $names += $Matches[1].Trim() } }
$visible = @()
foreach ($line in ($nets.output -split "`r?`n")) { if ($line -match '^SSID \d+ : (.*)$') { $visible += $Matches[1].Trim() } }
$state = ''; $ssid = ''; $signal = ''
foreach ($line in ($iface.output -split "`r?`n")) {
    if ($line -match '^\s+State\s+:\s(.+)$') { $state = $Matches[1].Trim() }
    if ($line -match '^\s+SSID\s+:\s(.+)$') { $ssid = $Matches[1].Trim() }
    if ($line -match '^\s+Signal\s+:\s(.+)$') { $signal = $Matches[1].Trim() }
}
$radios = $null
try {
""" + RADIOS_CHECK_SCRIPT.replace("@{ radios = $out }", "$radios = $out") + r"""
} catch { }
# Windows 11 24H2+: netsh needs Location permission to list networks/SSIDs.
$locBlocked = (([string]$nets.output + [string]$iface.output) -match 'location permission')
@{ service_code = $iface.code; state = $state; ssid = $ssid; signal = $signal; profiles = $names; visible = $visible; radios = $radios; location_blocked = $locBlocked }
"""


def _is_apipa(ip: str) -> bool:
    return ip.startswith("169.254.")


def _analyze_adapters(data, ctx):
    from ..nlp.classifier import load_kb
    from .common import device_finding
    out: list[Finding] = []
    adapters = [a for a in as_list((data or {}).get("adapters")) if not a.get("virtual")]
    for p in as_list((data or {}).get("problems")):
        out.append(device_finding(p, CATEGORY, list(NET_SYMPTOMS), load_kb(), confidence=0.9, what="network adapter"))
    if data is not None and not adapters and not out:
        out.append(Finding(
            id="net.no_adapter", category=CATEGORY, severity="critical", confidence=0.85,
            title="No network adapter was found",
            detail="Windows does not see any Wi-Fi or Ethernet adapter. The driver may be missing, or the adapter may be switched off in the firmware.",
            repairs=["device.rescan", "driver.windows_update"], symptoms=list(NET_SYMPTOMS),
            advice="If Windows Update cannot reach the internet, download the network driver from the manufacturer's website on another device."))
    up = [a for a in adapters if a.get("status") == "Up"]
    for a in adapters:
        if a.get("admin") == "Down" or a.get("status") == "Disabled":
            out.append(Finding(
                id="net.adapter_disabled", category=CATEGORY, severity="critical" if not up else "warning",
                confidence=0.92 if not up else 0.4,
                title=f"The network adapter '{a.get('name')}' is turned off",
                detail=f"'{a.get('desc')}' has been disabled, so it cannot connect.",
                repairs=["net.enable_adapter"], params={"name": a.get("name"), "_key": a.get("name")},
                evidence=a, symptoms=["no_internet", "wifi_problem" if a.get("wifi") else "ethernet_problem"]))
    if not up:
        wired = [a for a in adapters if not a.get("wifi") and a.get("status") == "Disconnected"]
        wifi = [a for a in adapters if a.get("wifi") and a.get("status") == "Disconnected"]
        if wired and not wifi and ("ethernet_problem" in ctx.symptoms or "no_internet" in ctx.symptoms):
            out.append(Finding(
                id="net.cable_unplugged", category=CATEGORY, severity="critical", confidence=0.8,
                title="The network cable is not connected",
                detail=f"The Ethernet adapter '{wired[0].get('name')}' reports no cable/link.",
                hardware=True, symptoms=["ethernet_problem", "no_internet"],
                advice="Check that the network cable is firmly plugged into the computer and the router (look for blinking lights). Try another cable or router port."))
    return out


def _analyze_ipconfig(data, ctx):
    out = []
    for c in as_list((data or {}).get("configs")):
        if c.get("virtual"):
            continue
        ips = [i for i in as_list(c.get("ipv4")) if i]
        gws = [g for g in as_list(c.get("gateway")) if g]
        alias = c.get("alias")
        if ips and all(_is_apipa(i) for i in ips):
            out.append(Finding(
                id="net.apipa", category=CATEGORY, severity="critical", confidence=0.93,
                title=f"'{alias}' did not get an address from the router",
                detail=f"The adapter has the automatic fallback address {ips[0]}, which means the router's DHCP did not answer.",
                repairs=["net.renew_ip", "net.restart_adapter", "net.reset_stack"],
                params={"name": alias, "_key": alias}, evidence=c,
                symptoms=["no_internet", "limited_connectivity", "wifi_problem", "ethernet_problem"],
                advice="If renewing does not help, restart the router (unplug it for 30 seconds)."))
        elif ips and not gws:
            out.append(Finding(
                id="net.no_gateway", category=CATEGORY, severity="warning", confidence=0.75,
                title=f"'{alias}' has no default gateway",
                detail="The connection has an IP address but no route to the internet.",
                repairs=["net.renew_ip", "net.restart_adapter"], params={"name": alias, "_key": alias}, evidence=c,
                symptoms=["no_internet", "limited_connectivity"]))
        elif c.get("dhcp") == "Disabled" and ips and gws and "no_internet" in ctx.symptoms:
            out.append(Finding(
                id="net.static_ip", category=CATEGORY, severity="info", confidence=0.3,
                title=f"'{alias}' uses a manually configured IP address",
                detail=f"Static address {ips[0]} with gateway {gws[0]}. If you did not set this deliberately, it may not match your router.",
                params={"name": alias}, evidence=c, symptoms=["no_internet", "limited_connectivity"],
                advice="If you did not configure this yourself, set the adapter to 'Obtain an IP address automatically' in network settings."))
    return out


def _analyze_connectivity(data, ctx):
    if not data:
        return []
    out = []
    gw_ok, ip_ok, dns_ok, pub_dns = data.get("gateway_ok"), data.get("internet_ip_ok"), data.get("dns_ok"), data.get("public_dns_ok")
    sym = ["no_internet", "dns_error", "limited_connectivity", "wifi_problem"]
    if data.get("gateway") is None and not ip_ok:
        out.append(Finding(
            id="net.offline", category=CATEGORY, severity="critical", confidence=0.7,
            title="The computer is not connected to any network",
            detail="There is no route to a router or the internet.",
            repairs=["net.restart_adapter", "net.reset_stack"], params={"_key": "offline"}, symptoms=sym))
    elif gw_ok is False and not ip_ok:
        out.append(Finding(
            id="net.gateway_unreachable", category=CATEGORY, severity="critical", confidence=0.85,
            title="The router is not responding",
            detail=f"The router/gateway at {data.get('gateway')} did not answer, so nothing can reach the internet.",
            repairs=["net.renew_ip", "net.restart_adapter"], params={"_key": data.get("gateway")}, evidence=data, symptoms=sym,
            advice="Restart the router (unplug it for 30 seconds). If you are on Wi-Fi, move closer to it."))
    elif not ip_ok and gw_ok:
        out.append(Finding(
            id="net.upstream_down", category=CATEGORY, severity="critical", confidence=0.85, hardware=True,
            title="Your router is working but the internet connection behind it is down",
            detail="The computer reaches the router, but no internet server answers. This is usually a router or internet provider problem, not this computer.",
            params={"_key": "upstream"}, evidence=data, symptoms=sym,
            advice="Restart the router and modem. If other devices are also offline, contact your internet provider."))
    elif ip_ok and not dns_ok:
        out.append(Finding(
            id="net.dns_failure", category=CATEGORY, severity="critical", confidence=0.93,
            title="Website names cannot be looked up (DNS problem)",
            detail=("The internet works by address, but name lookup fails"
                    + (" while public DNS works, so the configured DNS server is the problem." if pub_dns else ".")),
            repairs=["net.flush_dns", "net.set_public_dns", "net.reset_stack"], params={"_key": "dns"}, evidence=data,
            symptoms=["dns_error", "no_internet", "limited_connectivity"]))
    elif dns_ok and ip_ok and data.get("captive_portal"):
        out.append(Finding(
            id="net.captive_portal", category=CATEGORY, severity="warning", confidence=0.7,
            title="This network requires a sign-in page",
            detail="The network intercepts web traffic (hotel, airport or public Wi-Fi sign-in page).",
            params={"_key": "portal"}, evidence=data, symptoms=sym,
            advice="Open your browser and go to http://neverssl.com to bring up the network's sign-in page."))
    return out


def _analyze_proxy(data, ctx):
    if data and int(num(data.get("enabled"))) == 1 and data.get("reachable") is False:
        return [Finding(
            id="net.broken_proxy", category=CATEGORY, severity="critical", confidence=0.9,
            title="A proxy server is set but it does not respond",
            detail=f"Windows sends web traffic through the proxy '{data.get('server')}', which is unreachable. Adware sometimes sets this.",
            repairs=["net.disable_proxy"], params={"_key": data.get("server")}, evidence=data,
            symptoms=["no_internet", "slow_internet", "limited_connectivity"])]
    return []


def _analyze_wifi(data, ctx):
    if not data:
        return []
    out = []
    for r in as_list(data.get("radios")):
        if r.get("kind") == "WiFi" and r.get("state") == "Off":
            out.append(Finding(
                id="net.wifi_radio_off", category=CATEGORY, severity="critical", confidence=0.95,
                title="Wi-Fi is switched off",
                detail="The Wi-Fi radio is turned off (Wi-Fi toggle or airplane mode).",
                repairs=["radio.on"], params={"kind": "WiFi", "_key": "wifi"}, evidence=r, symptoms=["wifi_problem", "no_internet"]))
            return out
    state = (data.get("state") or "").lower()
    if data.get("location_blocked") and not as_list(data.get("visible")):
        out.append(Finding(
            id="net.wifi_location_blocked", category=CATEGORY, severity="info", confidence=0.5,
            title="Wi-Fi details are hidden by the Location privacy setting",
            detail="Windows only reveals nearby Wi-Fi networks to diagnostic tools when Location access is on, "
                   "so the doctor cannot check which networks are in range.",
            params={"_key": "wifi_location"}, evidence=data, symptoms=["wifi_problem"],
            advice="If Wi-Fi problems continue: Settings > Privacy & security > Location > turn on "
                   "'Location services' and 'Let desktop apps access your location', then run the diagnosis again."))
    if state.startswith("disconnected"):
        known_visible = [n for n in as_list(data.get("visible")) if n in as_list(data.get("profiles"))]
        if known_visible:
            out.append(Finding(
                id="net.wifi_disconnected", category=CATEGORY, severity="critical", confidence=0.85,
                title="Wi-Fi is on but not connected",
                detail=f"A saved network is in range ({', '.join(known_visible[:3])}) but the computer is not connected to it.",
                repairs=["net.wifi_connect", "net.restart_adapter"],
                params={"profile": known_visible[0], "_key": "wifi"}, evidence=data, symptoms=["wifi_problem", "no_internet"]))
        elif as_list(data.get("visible")):
            out.append(Finding(
                id="net.wifi_no_known", category=CATEGORY, severity="warning", confidence=0.6,
                title="Wi-Fi is not connected to any network",
                detail="Networks are in range, but none of them has been saved on this computer.",
                params={"_key": "wifi"}, evidence=data, symptoms=["wifi_problem", "no_internet"],
                advice="Click the network icon on the taskbar, pick your Wi-Fi network and enter its password."))
    sig = data.get("signal") or ""
    try:
        pct = int(sig.strip("% "))
    except ValueError:
        pct = None
    if pct is not None and pct < 35 and state.startswith("connected"):
        out.append(Finding(
            id="net.wifi_weak", category=CATEGORY, severity="warning", confidence=0.65, hardware=True,
            title=f"The Wi-Fi signal is weak ({pct}%)",
            detail=f"Connected to '{data.get('ssid')}' with a weak signal, which causes slow and dropping connections.",
            params={"_key": "signal"}, evidence=data, symptoms=["slow_internet", "wifi_problem"],
            advice="Move closer to the router, remove obstacles, or use the 5 GHz band / a Wi-Fi extender."))
    return out


def _analyze_net_services(data, ctx):
    return analyze_services(data, ctx, CATEGORY, list(NET_SYMPTOMS),
                            {"Dhcp": "Auto", "Dnscache": "Auto", "NlaSvc": "Auto", "WlanSvc": "Auto", "netprofm": "Manual"})


# ---------------------------------------------------------------- fault locator (needs the person's permission)
# Measures each layer separately so a bad connection can be blamed on the right place: this computer's
# Wi-Fi or cable, the router, the internet provider, the wider internet, name lookup (DNS) or secure web.
LOCATE_SCRIPT = r"""
$gwRoute = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object RouteMetric | Select-Object -First 1
$gw = $null; $alias = ''
if ($gwRoute -and $gwRoute.NextHop -ne '0.0.0.0') { $gw = [string]$gwRoute.NextHop; $alias = [string](Get-NetAdapter -InterfaceIndex $gwRoute.ifIndex -ErrorAction SilentlyContinue).Name }
$adapter = $null
if ($gwRoute) {
    $a = Get-NetAdapter -InterfaceIndex $gwRoute.ifIndex -ErrorAction SilentlyContinue
    if ($a) { $adapter = @{ name = [string]$a.Name; desc = [string]$a.InterfaceDescription; speed = [string]$a.LinkSpeed; wifi = ([string]$a.NdisPhysicalMedium -eq '9' -or [string]$a.PhysicalMediaType -match '802\.11') } }
}
$signal = $null; $channel = $null; $radio = ''
if ($adapter -and $adapter.wifi) {
    $w = Get-AicdNative 'netsh.exe' @('wlan', 'show', 'interfaces')
    foreach ($line in ($w.output -split "`r?`n")) {
        if ($line -match '^\s+Signal\s+:\s+(\d+)%') { $signal = [int]$Matches[1] }
        if ($line -match '^\s+Channel\s+:\s+(\d+)') { $channel = [int]$Matches[1] }
        if ($line -match '^\s+Radio type\s+:\s+(.+)$') { $radio = $Matches[1].Trim() }
    }
}
function Get-AicdHop([int]$ttl) {
    try {
        $o = New-Object Net.NetworkInformation.PingOptions($ttl, $true)
        $r = (New-Object Net.NetworkInformation.Ping).Send('1.1.1.1', 1000, (New-Object byte[] 32), $o)
        if ([string]$r.Status -in @('TtlExpired', 'Success')) { return [string]$r.Address }
    } catch { }
    return $null
}
$hop = $null
if ($gw) { foreach ($t in 2, 3) { $h = Get-AicdHop $t; if ($h -and $h -ne $gw) { $hop = $h; break } } }
$targets = [ordered]@{}
if ($gw) { $targets['router'] = $gw }
if ($hop) { $targets['provider'] = $hop }
$targets['internet_a'] = '1.1.1.1'
$targets['internet_b'] = '8.8.8.8'
$rtt = @{}; $lost = @{}
foreach ($k in $targets.Keys) { $rtt[$k] = New-Object System.Collections.Generic.List[double]; $lost[$k] = 0 }
for ($i = 0; $i -lt [int]$P.rounds; $i++) {
    $tasks = @{}
    foreach ($k in $targets.Keys) { try { $tasks[$k] = (New-Object Net.NetworkInformation.Ping).SendPingAsync($targets[$k], 1000) } catch { $tasks[$k] = $null } }
    foreach ($k in $targets.Keys) {
        try { $r = $tasks[$k].Result; if ([string]$r.Status -eq 'Success') { $rtt[$k].Add([double]$r.RoundtripTime) } else { $lost[$k]++ } }
        catch { $lost[$k]++ }
    }
    Start-Sleep -Milliseconds 250
}
$series = @{}
foreach ($k in $targets.Keys) { $series[$k] = @{ address = $targets[$k]; rtt = @($rtt[$k]); lost = $lost[$k] } }
# TCP fallback: some networks block ping but not the web
$tcp = @()
foreach ($i in 1..3) {
    $c = New-Object System.Net.Sockets.TcpClient; $sw = [Diagnostics.Stopwatch]::StartNew()
    try { $iar = $c.BeginConnect('1.1.1.1', 443, $null, $null); if ($iar.AsyncWaitHandle.WaitOne(2000) -and $c.Connected) { $tcp += [double]$sw.ElapsedMilliseconds } } catch { } finally { $c.Close() }
}
function Measure-AicdDns([string]$server) {
    $times = @()
    foreach ($n in 'www.microsoft.com', 'www.bing.com', 'www.office.com') {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        try { $null = Resolve-DnsName -Name $n -Server $server -DnsOnly -QuickTimeout -Type A -ErrorAction Stop; $times += [double]$sw.ElapsedMilliseconds } catch { }
    }
    return @{ server = $server; times = $times }
}
$sysDns = $null
try { $sysDns = @(Get-DnsClientServerAddress -InterfaceIndex $gwRoute.ifIndex -AddressFamily IPv4 -ErrorAction Stop).ServerAddresses | Select-Object -First 1 } catch { }
$dns = @{ system = $null; public = (Measure-AicdDns '1.1.1.1') }
if ($sysDns) { $dns.system = Measure-AicdDns ([string]$sysDns) }
$web = @{ ok = $false; ms = $null; status = 0; error = '' }
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $q = [Net.HttpWebRequest]::Create('https://www.microsoft.com/'); $q.Method = 'HEAD'; $q.Timeout = 10000
    $resp = $q.GetResponse(); $web.status = [int]$resp.StatusCode; $resp.Close()
    $web.ms = [double]$sw.ElapsedMilliseconds; $web.ok = ($web.status -ge 200 -and $web.status -lt 400)
} catch { $web.error = $_.Exception.Message }
@{ gateway = $gw; alias = $alias; adapter = $adapter; signal = $signal; channel = $channel; radio = $radio; hop = $hop;
   series = $series; tcp = $tcp; dns = $dns; web = $web }
"""

LOSS_BAD, LOSS_SEVERE = 5.0, 15.0           # percent of test messages lost
LOCAL_P95_MS, JITTER_MS = 100.0, 30.0       # router round trip (95th percentile), variation between messages
INTERNET_AVG_MS = 150.0
DNS_SLOW_MS = 250.0


def link_stats(series: dict) -> dict:
    """Loss %, average, 95th percentile and jitter of one ping series (None when nothing answered)."""
    rtt = [float(x) for x in as_list((series or {}).get("rtt"))]
    lost = int(num((series or {}).get("lost")))
    sent = len(rtt) + lost
    if not sent:
        return {"sent": 0, "loss": None, "avg": None, "p95": None, "jitter": None}
    out = {"sent": sent, "loss": round(100.0 * lost / sent, 1), "avg": None, "p95": None, "jitter": None}
    if rtt:
        srt = sorted(rtt)
        out["avg"] = round(sum(rtt) / len(rtt), 1)
        out["p95"] = srt[min(len(srt) - 1, int(round(0.95 * (len(srt) - 1))))]
        out["jitter"] = round(sum(abs(a - b) for a, b in zip(rtt, rtt[1:])) / max(1, len(rtt) - 1), 1) if len(rtt) > 1 else 0.0
    return out


def _median(values) -> float | None:
    v = sorted(float(x) for x in as_list(values))
    return v[len(v) // 2] if v else None


def _layer(name: str, st: dict | None, note: str = "") -> str:
    if not st or st.get("loss") is None:
        return f"{name}: not measured{(' (' + note + ')') if note else ''}"
    if st["loss"] >= 100:
        return f"{name}: no answer{(' (' + note + ')') if note else ''}"
    mark = "✔" if st["loss"] < LOSS_BAD else "✖"
    return f"{mark} {name}: {st['loss']:g}% lost, {st['avg']:g} ms average, ±{st['jitter']:g} ms"


def _analyze_locate(data, ctx):
    if not data:
        return []
    series = data.get("series") or {}
    router = link_stats(series.get("router")) if series.get("router") else None
    provider = link_stats(series.get("provider")) if series.get("provider") else None
    inet = [link_stats(series.get(k)) for k in ("internet_a", "internet_b") if series.get(k)]
    inet = [i for i in inet if i["loss"] is not None]
    best = min(inet, key=lambda i: (i["loss"], i["avg"] or 1e9)) if inet else None
    tcp_ok = bool(as_list(data.get("tcp")))
    adapter = data.get("adapter") or {}
    wifi = bool(adapter.get("wifi"))
    signal = data.get("signal")
    dns = data.get("dns") or {}
    sys_ms = _median((dns.get("system") or {}).get("times"))
    pub_ms = _median((dns.get("public") or {}).get("times"))
    web = data.get("web") or {}
    link_name = "Wi-Fi to the router" + (f" (signal {signal}%)" if signal is not None else "") if wifi else "Cable to the router"
    router_silent = router is not None and router["loss"] is not None and router["loss"] >= 100
    lines = [f"✔ This computer: {adapter.get('desc') or adapter.get('name') or 'network adapter'} ({adapter.get('speed') or '?'})"
             if adapter else "✖ This computer: no adapter with a route to the internet",
             _layer(link_name, router, "some routers do not answer tests; this alone is not a fault" if router_silent else ""),
             _layer("Internet provider (first stop after the router)", provider,
                    "many providers do not answer tests" if provider and provider["loss"] == 100 else ""),
             _layer("Internet (Cloudflare 1.1.1.1 / Google 8.8.8.8)", best,
                    "ping is blocked, but a web connection works" if best and best["loss"] >= 100 and tcp_ok else "")]
    lines.append(f"{'✔' if sys_ms is not None and sys_ms < DNS_SLOW_MS else '✖'} Name lookup (DNS): "
                 + (f"{sys_ms:g} ms with your DNS server" if sys_ms is not None else "your DNS server did not answer")
                 + (f", {pub_ms:g} ms with Cloudflare" if pub_ms is not None else ""))
    lines.append(f"✔ Secure web page: opened in {web.get('ms'):g} ms" if web.get("ok") and web.get("ms") is not None
                 else f"✖ Secure web page: did not open ({web.get('error') or ('error ' + str(web.get('status')))})")
    ladder = "\n".join(lines)
    evidence = {"router": router, "provider": provider, "internet": best, "tcp_ms": as_list(data.get("tcp")),
                "dns_system_ms": sys_ms, "dns_public_ms": pub_ms, "web": web, "signal": signal,
                "channel": data.get("channel"), "radio": data.get("radio")}
    sym = ["slow_internet", "no_internet", "wifi_problem" if wifi else "ethernet_problem"]
    out = [Finding(id="net.path_summary", category=CATEGORY, severity="info", confidence=0.5,
                   title="Network path measured layer by layer", detail=ladder, params={"_key": "path"},
                   evidence=evidence, symptoms=sym)]
    local_bad = router is not None and router["loss"] is not None and LOSS_BAD <= router["loss"] < 100
    if local_bad:
        severe = router["loss"] >= LOSS_SEVERE
        out.append(Finding(
            id="net.local_loss", category=CATEGORY, severity="critical" if severe else "warning", confidence=0.85,
            title=f"The connection between this computer and the router loses {router['loss']:g}% of messages",
            detail=("Messages are lost before they even reach the router, so the problem is on this side: "
                    + ("the Wi-Fi link" + (f" (signal {signal}%)" if signal is not None else "") if wifi else "the cable or network port")
                    + ". Everything online is slow or drops while this happens.\n" + ladder),
            repairs=["net.restart_adapter"], params={"name": data.get("alias") or adapter.get("name"), "_key": "local_loss"},
            evidence=evidence, symptoms=sym,
            advice=("Move closer to the router or remove obstacles, use the 5 GHz network if your router has one, or "
                    "use a cable to compare." if wifi else "Try another cable or another port on the router.")))
    elif router is not None and router.get("p95") is not None and (router["p95"] > LOCAL_P95_MS or (router["jitter"] or 0) > JITTER_MS):
        out.append(Finding(
            id="net.local_lag", category=CATEGORY, severity="warning", confidence=0.7,
            title=f"Delays to the router are uneven (up to {router['p95']:g} ms, ±{router['jitter']:g} ms)",
            detail=("The router itself answers slowly or unevenly. On Wi-Fi this usually means interference or a busy "
                    "channel; calls and games stutter even when downloads look fine.\n" + ladder),
            params={"_key": "local_lag"}, evidence=evidence, symptoms=sym,
            advice=("Use the 5 GHz network, move closer to the router, or restart the router." if wifi else
                    "Restart the router; if it stays, the router may be overloaded.")))
    router_fine = router is None or router_silent or (router["loss"] is not None and router["loss"] < 3)
    if best and router_fine and not local_bad:
        if LOSS_BAD <= best["loss"] < 100 or (best["loss"] >= 100 and not tcp_ok and not router_silent and router is not None):
            where = ("from the first stop at your internet provider onwards"
                     if provider and provider["loss"] is not None and provider["loss"] >= LOSS_BAD and provider["loss"] < 100
                     else "after your router")
            out.append(Finding(
                id="net.upstream_loss", category=CATEGORY, severity="critical" if best["loss"] >= LOSS_SEVERE else "warning",
                confidence=0.8, hardware=True,
                title=f"The internet connection loses {best['loss']:g}% of messages {where}",
                detail=("This computer and its link to the router are fine; messages get lost "
                        f"{where}. That is the router's internet side, the modem or the internet provider, "
                        "not this computer.\n" + ladder),
                params={"_key": "upstream_loss"}, evidence=evidence, symptoms=sym,
                advice=("Restart the modem and router (unplug for 30 seconds). If it continues, contact your internet "
                        "provider and give them these measurements (the report has them).")))
        elif best["avg"] is not None and (best["avg"] > INTERNET_AVG_MS or (best["jitter"] or 0) > JITTER_MS):
            out.append(Finding(
                id="net.upstream_slow", category=CATEGORY, severity="warning", confidence=0.7, hardware=True,
                title=f"The internet connection is slow beyond the router ({best['avg']:g} ms, ±{best['jitter']:g} ms)",
                detail=("The link to the router is fine, but the way to the internet is slow or uneven. This is the "
                        "internet provider's line or a busy connection at home (someone downloading or streaming).\n"
                        + ladder),
                params={"_key": "upstream_slow"}, evidence=evidence, symptoms=sym,
                advice="Pause big downloads and streams on other devices, restart the router, then test again; "
                       "if it stays slow, contact your internet provider."))
    if sys_ms is not None and pub_ms is not None and sys_ms > DNS_SLOW_MS and pub_ms < 0.5 * sys_ms:
        out.append(Finding(
            id="net.dns_slow", category=CATEGORY, severity="warning", confidence=0.75,
            title=f"Website names are looked up slowly ({sys_ms:g} ms; Cloudflare needs {pub_ms:g} ms)",
            detail="Every new website waits for this lookup first, so pages start slowly even on a fast connection.\n" + ladder,
            repairs=["net.set_public_dns"], params={"_key": "dns_slow"}, evidence=evidence,
            symptoms=["slow_internet", "dns_error"]))
    return out


CHECKS = [
    Check("net.adapters", "Network adapters", CATEGORY, ADAPTERS_SCRIPT, _analyze_adapters, symptoms=NET_SYMPTOMS),
    Check("net.ipconfig", "IP configuration", CATEGORY, IPCONFIG_SCRIPT, _analyze_ipconfig, symptoms=NET_SYMPTOMS),
    Check("net.connectivity", "Internet connectivity test", CATEGORY, CONNECTIVITY_SCRIPT, _analyze_connectivity,
          timeout=60, symptoms=NET_SYMPTOMS, network_test=True),
    Check("net.proxy", "Proxy settings", CATEGORY, PROXY_SCRIPT, _analyze_proxy, symptoms=NET_SYMPTOMS),
    Check("net.wifi", "Wi-Fi status", CATEGORY, WIFI_SCRIPT, _analyze_wifi, timeout=45,
          symptoms=("wifi_problem", "no_internet", "slow_internet")),
    Check("net.services", "Networking services", CATEGORY,
          services_script(["Dhcp", "Dnscache", "NlaSvc", "WlanSvc", "netprofm"]), _analyze_net_services, symptoms=NET_SYMPTOMS),
    Check("net.locate", "Where the connection breaks (router, provider, internet, DNS)", CATEGORY, LOCATE_SCRIPT,
          _analyze_locate, timeout=120, quick=False, network_test=True, params={"rounds": 20},
          symptoms=("slow_internet", "wifi_problem", "no_internet", "ethernet_problem", "limited_connectivity")),
]

CONN_VERIFY = ("net.adapters", "net.ipconfig", "net.connectivity")

REPAIRS = [
    Repair("net.enable_adapter", "Turn the network adapter on", "Enables the disabled network adapter.", CATEGORY,
           "Enable-NetAdapter -Name $P.name -Confirm:$false -ErrorAction Stop\nStart-Sleep -Seconds 8\n"
           "@{ status = [string](Get-NetAdapter -Name $P.name).Status }",
           risk=RISK_MODERATE, admin=True, verify_checks=CONN_VERIFY,
           rollback_script="Disable-NetAdapter -Name $P.name -Confirm:$false\n@{ restored = $true }"),
    Repair("net.restart_adapter", "Restart the network adapter",
           "Turns the network adapter off and on again (connection drops for a few seconds).", CATEGORY,
           r"""
$names = @()
if ($P.name) { $names = @([string]$P.name) } else { $names = @(Get-NetAdapter -Physical | Where-Object { $_.Status -ne 'Disabled' } | ForEach-Object { $_.Name }) }
foreach ($n in $names) { Restart-NetAdapter -Name $n -Confirm:$false -ErrorAction Stop }
Start-Sleep -Seconds 12
@{ restarted = $names }
""", risk=RISK_MODERATE, admin=True, verify_checks=CONN_VERIFY, timeout=90),
    Repair("net.renew_ip", "Get a new IP address from the router",
           "Releases and renews the IP address (like 'ipconfig /release' and '/renew').", CATEGORY,
           r"""
$rel = Get-AicdNative 'ipconfig.exe' @('/release')
Start-Sleep -Seconds 2
$ren = Get-AicdNative 'ipconfig.exe' @('/renew')
Start-Sleep -Seconds 4
@{ release = $rel.code; renew = $ren.code; output = $ren.output.Substring(0, [Math]::Min(800, $ren.output.Length)) }
""", risk=RISK_MODERATE, admin=True, verify_checks=CONN_VERIFY, timeout=120),
    Repair("net.flush_dns", "Clear the DNS cache", "Removes stale or corrupted name lookups from the DNS cache.", CATEGORY,
           "$r = Get-AicdNative 'ipconfig.exe' @('/flushdns')\n@{ code = $r.code; output = $r.output }",
           risk=RISK_SAFE, admin=False, verify_checks=("net.connectivity",)),
    Repair("net.set_public_dns", "Use a reliable public DNS server",
           "Changes the DNS servers of the active connection to Cloudflare (1.1.1.1) and Google (8.8.8.8). "
           "The previous settings are saved and can be restored from History.", CATEGORY,
           r"""
$idx = @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object { [int]$_.InterfaceIndex } | Sort-Object -Unique | Where-Object { $n = $_; @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.ifIndex -eq $n -and $_.Status -eq 'Up' }).Count -gt 0 })
if ($idx.Count -eq 0) { throw 'No connected network was found.' }
foreach ($i in $idx) { Set-DnsClientServerAddress -InterfaceIndex $i -ServerAddresses @('1.1.1.1', '8.8.8.8') }
Clear-DnsClientCache
Start-Sleep -Seconds 2
@{ interfaces = $idx }
""", risk=RISK_MODERATE, admin=True, verify_checks=("net.connectivity",),
           backup_script=r"""
$saved = @()
foreach ($i in @(Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | ForEach-Object { [int]$_.InterfaceIndex } | Sort-Object -Unique | Where-Object { $n = $_; @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.ifIndex -eq $n -and $_.Status -eq 'Up' }).Count -gt 0 })) {
    $guid = @(Get-NetAdapter | Where-Object { $_.ifIndex -eq $i })[0].InterfaceGuid
    $static = @((Get-DnsClientServerAddress -InterfaceIndex $i -AddressFamily IPv4).ServerAddresses)
    $dhcpDns = [string](Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\$guid" -Name NameServer -ErrorAction SilentlyContinue).NameServer
    $saved += [pscustomobject]@{ ifindex = $i; servers = $static; manual = $dhcpDns }
}
@{ interfaces = $saved }
""",
           rollback_script=r"""
foreach ($s in @($B.interfaces)) {
    if ([string]::IsNullOrWhiteSpace([string]$s.manual)) { Set-DnsClientServerAddress -InterfaceIndex $s.ifindex -ResetServerAddresses }
    else { Set-DnsClientServerAddress -InterfaceIndex $s.ifindex -ServerAddresses (([string]$s.manual) -split '[ ,]+' | Where-Object { $_ }) }
}
Clear-DnsClientCache
@{ restored = $true }
"""),
    Repair("net.disable_proxy", "Turn off the broken proxy",
           "Switches off the unreachable proxy server so the browser connects directly. The old setting is saved.", CATEGORY,
           r"""
$p = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
Set-ItemProperty -Path $p -Name ProxyEnable -Value 0 -Type DWord
@{ done = $true }
""", risk=RISK_SAFE, verify_checks=("net.proxy", "net.connectivity"),
           backup_script=r"""
$k = Get-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
@{ enable = [int]$k.ProxyEnable; server = [string]$k.ProxyServer }
""",
           rollback_script=r"""
Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -Name ProxyEnable -Value ([int]$B.enable) -Type DWord
@{ restored = $true }
"""),
    Repair("net.wifi_connect", "Connect to your saved Wi-Fi network", "Connects to the saved Wi-Fi network that is in range.",
           CATEGORY,
           r"""
$r = Get-AicdNative 'netsh.exe' @('wlan', 'connect', ('name=' + [string]$P.profile))
Start-Sleep -Seconds 10
@{ code = $r.code; output = $r.output }
""", risk=RISK_SAFE, verify_checks=("net.wifi", "net.connectivity")),
    Repair("net.reset_stack", "Reset the Windows network stack",
           "Resets Winsock and TCP/IP to their default state (like 'netsh winsock reset'). Fixes deeply corrupted network "
           "settings. A restart is required, and VPN software may need reinstalling.", CATEGORY,
           r"""
$w = Get-AicdNative 'netsh.exe' @('winsock', 'reset')
$i = Get-AicdNative 'netsh.exe' @('int', 'ip', 'reset')
@{ winsock = $w.code; ip = $i.code; reboot = $true }
""", risk=RISK_DISRUPTIVE, admin=True, reboot_required=True, verify_checks=CONN_VERIFY, timeout=120),
]
