# AI Computer Doctor: capability audit and innovation plan

Version audited: **1.9.1** (commit `dde12ba`), December 2026.
Method: I read the source directly and counted from the live registry (`aicd.modules.CHECKS` / `REPAIRS`),
not from the documents. "Verified" means it ran on the real Windows 11 test PC; everything else is marked by
what was really done.

---

## 0. What the code actually is (facts)

| Item | Measured |
|---|---|
| Code size | 11,742 lines of Python, plus about 3,000 lines of embedded PowerShell inside the modules |
| Diagnostic checks | **66** (63 Windows, 3 Linux), across 20 modules |
| Repairs | **94** (84 Windows, 10 Linux). 35 have a rollback script, 31 have a custom verify function; the rest are verified by re-running the check that found the problem |
| Symptom knowledge base | 62 symptoms, 29 synonym groups, 23 Device Manager codes, 19 blue-screen codes, 15 Windows Update error codes |
| Tests | 185 unit and scenario tests: all simulated Windows / Linux, except the PowerShell runtime tests (real PowerShell on Linux) |
| UI | One tkinter file (`ui/app.py`, 1,498 lines): pages Home, Diagnose, Health, Hardware, Reports, History, Settings |
| Engine | classify → choose checks (4 in parallel, each a separate PowerShell process) → findings → rank (confidence × severity × relevance) → consent → restore point → backup → run → verify → rollback → history (SQLite) |
| Monitoring | Polling every 15 minutes (`monitor/health.py`); trend predictions only for disk filling, a disk's health changing, and a jump in crashes (`monitor/watch.py`) |
| AI | Optional local Ollama, used only to map unclear wording onto known symptoms and to word the summary. It never chooses commands (`nlp/llm.py`) |
| Offline recovery | Windows PE console (`rescue/`): 7 diagnoses, 5 repairs, copy-only file rescue, BitLocker unlock |
| Placeholders found | **None.** The word search found only the text box hint. No button exists without code behind it |

---

## 1. Existing capability inventory (classified)

### 1. Fully implemented and verified on the real PC
| Capability | Evidence |
|---|---|
| Windows build (PyInstaller): both exes, zip | Built on the test PC; 185 tests passed there |
| App window starts; recovery console starts and lists Windows installations | Run on the test PC (a crash with locked registry files was found and fixed) |
| Plain-language classifier (typos, synonyms, follow-up questions) | Real PC plus 10 tests |
| Targeted read-only diagnosis (problem-based check selection) | Real PC, read-only |
| `--health` snapshot, notifications, early warnings | Real PC (FEATURE_STATUS) |
| Recycle Bin reading (3,451 items) | Real PC, read-only |

### 2. Implemented but not tested enough (works in simulation only)
- **Repairs:** all 94, with their rollback scripts and verification. No repair has been recorded on a real fault (the brightness fix on another PC was not logged).
- **Restore points and undo:** restore point before big repairs; undo one change or a whole session.
- **Hardware Doctor:** inventory, WHEA errors, memory test, disks, battery, temperature, fans.
- **Crash dumps:** blue-screen dump reader (`core/crashdump.py`).
- **Packaging:** install, uninstall, portable mode, update from USB.
- **Reports:** PDF export via Edge, technician report, "medical record".
- **Other:** Windows Sandbox self-test; voice input.
- **USB Recovery Doctor:** every diagnosis and repair; the stick builder script.
- **Linux:** the Linux module.

### 3. Partially implemented
| Area | What exists | What is missing (seen in the code) |
|---|---|---|
| Predictive failure | Disk-full trend; disk health change; crash surge | No SMART trend (wear, temperature, error counters are read but not stored as a series); no battery or thermal trend |
| Learning from repairs | `repair_stats` moves repeatedly failing repairs to the end; "found before / last fixed by" | No escalation when the same fix keeps being needed; nothing learned across findings |
| Boot performance | Reads total boot time (event 100) | Doesn't read events 101–110, which **name** the slow app, driver or service |
| Wi-Fi | One snapshot: state, SSID, signal %, saved profiles | No stability over time, no BSSID or channel, no disconnect events (WLAN-AutoConfig log), no `wlanreport`, no congestion estimate |
| Packet loss / latency | One ping to gateway and 1.1.1.1 | No series, no jitter, no per-hop location of loss |
| Event-log intelligence | Fixed event IDs per check (BSOD 1001, Kernel-Power 41, WHEA, SCM 7031…, app 1000/1002, MSI, TDR 4101, disk/NTFS) | No general "what is new or abnormal" analysis; no list of harmless noise |
| Battery | Design vs full capacity → wear % | No cycle count, charge rate or weak-charger detection (`powercfg /batteryreport`, `BatteryStatus.ChargeRate`) |
| Thermal | ACPI thermal zones, processor % of max | ACPI zones are missing or wrong on many laptops; no short load test to see heat build up |
| Drivers | Device Manager errors; "outdated" by date | No "driver installed just before the problem began"; no rollback to the previous package |
| Root-cause analysis | Ranking by symptom match | No reasoning across findings (one disk fault explaining slowness + crashes + failed updates) |
| AI | Symptom mapping and summary (optional) | No planning, no conversation memory, no allow-listed online research |
| Repair verification | Re-runs the same check | Same method that found the problem, so not independent, except the 31 custom verifiers |

### 4. UI-only or placeholder
None found. Two items exist in the UI but have **no real-PC record**: voice input and the Health page itself.

### 5. Completely missing
- **Change tracking:** a timeline of what changed when (drivers, updates, apps, settings) linked to when a problem began.
- **Peripheral flakiness:** USB connect/disconnect churn (Kernel-PnP 400/410/420), USB selective-suspend fixes.
- **Audio proof:** checking that sound really plays (peak meter while a test tone plays).
- **Network ladder:** a layer-by-layer network locator (link → DHCP → gateway → ISP hop → DNS → HTTP → site).
- **Per-PC normal:** a baseline of what is normal for this PC (boot time, idle CPU/RAM, temperatures).
- **Event-log spikes:** "new error source this week" detection.
- **Update log decoding:** reading the `WindowsUpdateClient/Operational` events and decoding the error codes they contain.
- **Disk cleanup advice:** large folders, duplicate installers, old Windows.old (exists only as a flag).
- **Online research:** with allow-listed sources (requested earlier).
- **Earlier batch (agreed, not built):** START helper, one-YES "Fix everything", install Windows only when none exists, disk split, boot-menu recovery entry, Windows.old copy-back.

### 6. Impossible or restricted without extra hardware or permissions
| Capability | Why |
|---|---|
| CPU package temperature, fan RPM on most laptops | Needs a kernel driver (WinRing0 and similar are on Microsoft's vulnerable-driver blocklist; Defender flags them). Only ACPI / WMI values are allowed |
| Wi-Fi spectrum interference | Needs special radio hardware; only "networks visible per channel" is possible |
| SMART raw attributes behind Intel RST / RAID | The controller hides them; Windows reliability counters may be empty |
| Wi-Fi details on Windows 11 24H2+ | `netsh wlan` needs Location permission (already detected) |
| Battery cycle count | Only when the firmware reports it |
| Many system repairs | Need administrator rights; the test PC user is not an admin |
| Repairing hardware | Impossible; reported as advice (already done) |

---

## 2. Improvement proposals (35), by category

Columns: **Gain** = practical usefulness and accuracy; **Diff** = difficulty (S, M, L); **Perf** = runtime cost.

### A. Intelligent diagnostics
| # | Proposal | How (technical) | Gain | Diff | Perf | Acceptance test |
|---|---|---|---|---|---|---|
| A1 | **Cross-finding root cause** | Rule table `explains: {cause_finding: [symptom/finding ids]}`; a cause that explains several observed findings gets more weight, and the explained ones are grouped under it | High | M | none | Disk failing + slow + update failures → one root cause shown first, 3 grouped under it (scenario test) |
| A2 | **Multi-symptom input** | Classifier returns several symptom groups; engine diagnoses each and correlates | High | M | low | "no sound and wifi drops" → audio and network checks both run, 2 problems reported |
| A3 | **Event-log spike detector** | 7-day vs 30-day count per (provider, id) for Error/Critical; harmless-noise list (DCOM 10016, etc.) | High | M | 1–3 s | A seeded new error source appears in "new this week"; listed harmless events never appear |
| A4 | **Recurring-problem escalation** | If the same finding is fixed 3× in 30 days, skip the quick fix and run deeper checks (driver, hardware) | High | S | none | Third recurrence offers the deeper cause instead of the same repair |
| A5 | **Diagnosis comparison** | Diff two sessions: new, gone and unchanged findings | Med | S | none | History page shows the diff of two chosen sessions |
| A6 | **Information-gain questions** | Pick the follow-up question that best separates the remaining candidate causes (entropy over KB) | Med | M | none | Average questions to a correct area ≤ 2 on a 40-complaint test set |
| A7 | **Confidence with evidence trail** | Each finding lists its evidence items and their weight; shown as "why I think so" | High | S | none | Every finding in a report has ≥ 1 evidence line |

### B. Network intelligence
| # | Proposal | How | Gain | Diff | Perf | Acceptance test |
|---|---|---|---|---|---|---|
| B1 | **Layer ladder ("where it breaks")** | Ordered probes: adapter → link → DHCP lease → gateway ARP/ping → first ISP hop (`tracert -h 3`) → DNS (system and 1.1.1.1) → HTTP → named site. First failing layer = cause | Very high | M | 5–15 s | Fake each layer failing; the right layer is named each time |
| B2 | **Packet loss / latency / jitter test** | 60–120 s of pings to gateway and to an internet host; loss %, average, p95, jitter per target | Very high | S | 1–2 min (only when asked) | Loss to internet but not gateway → "ISP/router side"; loss to gateway → "Wi-Fi/LAN side" |
| B3 | **Wi-Fi flight recorder** | Background (opt-in): every 30 s log RSSI, BSSID, channel, rate; read WLAN-AutoConfig events 8003, 11004, 11005, 8002 | High | M | tiny | After 1 day, drops are counted and linked to roaming, power saving or a weak signal |
| B4 | **Channel congestion estimate** | `netsh wlan show networks mode=bssid` → networks per channel, strongest neighbours | Med | S | 2 s | Report names the busiest channel and suggests 5 GHz when 2.4 GHz is crowded |
| B5 | **DHCP and IP troubleshooting** | DHCP client events (Dhcp-Client 1001/1003, 50013), APIPA, duplicate IP (Tcpip 4199), lease times | High | S | 1 s | Duplicate IP event → finding with "renew IP" repair |
| B6 | **Adapter failure detection** | NDIS/driver reset events, `Get-NetAdapterStatistics` errors, link up/down flapping | Med | S | 1 s | Flapping adapter → finding naming the adapter and driver date |
| B7 | **Adapter power-saving fix** | Turn off "allow the computer to turn off this device" (`Set-NetAdapterPowerManagement`) with backup/rollback | High | S | none | Setting changed and verified; rollback restores it |
| B8 | **Automatic recovery ladder** | Repairs ordered from least to most disruptive with re-test after each (flush DNS → renew → restart adapter → reset stack) | High | S | per step | Stops at the first step that makes the B1 ladder pass |

### C. Hardware intelligence
| # | Proposal | How | Gain | Diff | Perf | Acceptance test |
|---|---|---|---|---|---|---|
| C1 | **SMART / NVMe trend** | Store wear, temperature, read/write error counters per disk in the watch database; slope alerts | High | S | none | Rising error counter over 3 snapshots → warning with "copy files now" |
| C2 | **Battery report analysis** | Parse `powercfg /batteryreport /xml`: cycle count, capacity history, recent drain rate | High | S | 2 s | Report shows cycles and capacity trend; worn battery identified |
| C3 | **Weak charger detection** | `root/wmi BatteryStatus` ChargeRate/DischargeRate while plugged in | Med | S | 1 s | Plugged in but discharging → "charger too weak or faulty" |
| C4 | **Thermal ramp test** | 30 s CPU load in a background process; sample processor performance % and thermal zones; see if speed drops | High | M | 30 s (only when asked) | Throttling below 70% within 30 s → "cooling problem (dust/fan)" |
| C5 | **Memory pressure diagnosis** | Commit charge vs limit, hard faults/s, top committers, paging file size | High | S | 2 s | High commit with small page file → finding with a page-file repair (with rollback) |
| C6 | **USB / peripheral churn** | Kernel-PnP 400/410/420 and device arrival/removal counts per device | High | S | 1 s | A device reconnecting 20× a day is named; USB selective-suspend fix offered |
| C7 | **Driver timeline and rollback** | `pnputil /enum-drivers` plus Setup/Kernel-PnP install events → newest driver before the problem; reinstall the older package from DriverStore | Very high | M | 2 s | Simulated: problem began after driver X → rollback offered and verified |

### D. Windows intelligence
| # | Proposal | How | Gain | Diff | Perf | Acceptance test |
|---|---|---|---|---|---|---|
| D1 | **Boot culprit naming** | Diagnostics-Performance events 101–110 (app, driver, service, each with ms cost) | Very high | S | 1 s | Report names the top 3 boot delays with seconds |
| D2 | **Service failure patterns** | SCM 7031/7034 counts per service over time, crash loops | Med | S | none (already read) | Service crashing 5×/day → finding with restart and "update the app" advice |
| D3 | **Windows Update decoder** | WindowsUpdateClient/Operational 20/25/31 with HRESULT → KB table; CBS.log last error | High | M | 2 s | Real error code → plain explanation and the matching repair |
| D4 | **App crash analysis** | Group 1000/1002 by app + faulting module; known modules (e.g. `ucrtbase`, GPU drivers) → targeted fix | High | S | none (already read) | Same faulting module across 3 apps → shared cause (runtime/driver) reported |
| D5 | **Disk cleanup advisor** | Large folders (top 20 in the profile), Windows.old, old installers in Downloads, Delivery Optimization; only suggestions for personal files | Med | S | 5–30 s | Shows sizes; never deletes personal files; system junk via existing repairs |
| D6 | **Registry investigation (read-only)** | Only known, documented keys (policies, Run keys, IFEO debugger hijacks, file associations) | Med | S | 1 s | IFEO "debugger" hijack detected; no general registry cleaning |

### E. Autonomous repair intelligence
| # | Proposal | How | Gain | Diff | Perf | Acceptance test |
|---|---|---|---|---|---|---|
| E1 | **Independent verifier** | Every repair gets a second, different probe (DNS fix → resolve AND HTTP; audio → endpoint state AND peak meter; service → state AND its function) | Very high | M | small | A fake where check passes but the real function fails → outcome is not "resolved" |
| E2 | **Explain-before-repair card** | Cause, evidence, what will change, risk, undo plan, shown before consent | High | S | none | Every consent dialog has all five parts |
| E3 | **Repair plans** | Ordered plan for multi-finding cases (cause first, then dependent ones), re-diagnose between steps | High | M | none | Fixing the cause removes dependent findings without running their repairs |
| E4 | **Crash-safe repair journal** | Write intent before each step; on next start, finish or roll back an interrupted repair | High | M | none | Kill the process mid-repair (test) → next start offers rollback |
| E5 | **Hash-chained repair history** | Each history row stores the hash of the previous one; tampering visible | Low–Med | S | none | Edited row → "history changed" warning |

### F. AI and advanced intelligence
| # | Proposal | How | Gain | Diff | Perf | Acceptance test |
|---|---|---|---|---|---|---|
| F1 | **Conversation session** | Keep context across follow-ups ("it's still slow") linked to the last session | High | M | none | Follow-up re-uses findings and only re-checks what changed |
| F2 | **Local case base** | Store (symptoms, findings, fix, outcome); suggest what worked on similar past cases | High | S | none | Second identical case shows "last time X fixed it" first |
| F3 | **Constrained local AI planner** | Small local model (3–4B quantised, CPU, ~3 GB RAM, fits 16 GB) proposes checks from the catalogue as JSON; rules validate; never writes code | Med | M | 5–20 s per answer | Invalid tool names rejected; deterministic engine still decides |
| F4 | **Allow-listed online research** | With consent: search Microsoft Learn/Support and the device maker by error code, map results to existing repairs, show the rest as steps | High | M | network | Never runs downloaded code; results shown with source links |
| F5 | **Two independent methods per diagnosis** | e.g. disk health = SMART flag AND reliability counters AND disk events; disagreement lowers confidence | High | M | small | Conflicting sources → "possible", not "confirmed" |
| F6 | **Offline mode marker** | Every check declares if it needs internet; in offline mode those are skipped with a note | Med | S | none | No network calls in offline mode (test with blocked sockets) |

---

## 3. Original innovations (17)

Each entry covers: problem, why existing tools fall short, how it works, dependencies, compatibility, privacy, difficulty, performance, and an acceptance test.

**I1. Change-to-symptom timeline ("what changed right before it broke")**
- **Problem:** most PC faults start after a change, but people don't know what changed.
- **Why others fall short:** Reliability Monitor shows events with no link to the complaint; cleaners ignore it.
- **How:** build a timeline from driver installs (Kernel-PnP / DeviceSetupManager events, `pnputil`), updates (WindowsUpdateClient 19), MSI installs (11707), Appx installs, new Run entries, and power or setting changes. Ask "since when?", then rank the changes in the 72 h before the start by how closely they relate to the complaint's category.
- **Dependencies:** none (event logs).
- **Compatibility:** Windows 10/11.
- **Privacy:** local only.
- **Difficulty:** M. **Performance:** 2–4 s.
- **Acceptance test:** a simulated driver install 1 day before "Wi-Fi drops" is ranked first, with a rollback offer.

**I2. Proof-of-sound / proof-of-mic test**
- **Problem:** "unmuted" doesn't mean sound plays.
- **Why others fall short:** tools only check settings.
- **How:** play a short tone through the default endpoint and read `IAudioMeterInformation` peak on that endpoint; for the mic, read the input peak while asking the user to speak.
- **Dependencies:** Core Audio COM (already used in `audio.py`).
- **Compatibility:** Windows 10/11.
- **Privacy:** audio is not recorded, only levels.
- **Difficulty:** M. **Performance:** 3 s.
- **Acceptance test:** peak > threshold during the tone means verified; muted hardware means "not resolved".

**I3. Network fault locator with blame by layer**
- **Problem:** "internet is bad" could be Wi-Fi, router, ISP, DNS or one website.
- **Why others fall short:** Windows' troubleshooter checks one thing and gives generic advice.
- **How:** B1 ladder + B2 loss/latency per layer, presented as "Wi-Fi OK → router OK → ISP loses 9% → DNS OK".
- **Dependencies:** none.
- **Compatibility:** all.
- **Privacy:** pings public anycast IPs only.
- **Difficulty:** M. **Performance:** 1–2 min when asked.
- **Acceptance test:** each injected failure layer is named correctly in 6 scenarios.

**I4. Wi-Fi flight recorder with drop explanations**
- **Problem:** drops happen when nobody is watching.
- **Why others fall short:** no consumer tool links a drop to its cause.
- **How:** opt-in sampler (30 s) plus WLAN-AutoConfig events. Each drop is labelled weak signal, roaming between access points, adapter power saving, driver reset, or router side.
- **Dependencies:** netsh, event log.
- **Compatibility:** Windows 11; Location permission on 24H2.
- **Privacy:** SSIDs stored locally, removable.
- **Difficulty:** M. **Performance:** < 0.1% CPU.
- **Acceptance test:** a replayed event log gives the right label per drop.

**I5. "Normal for this PC" baseline**
- **Problem:** fixed thresholds are wrong for many machines.
- **Why others fall short:** tools use generic limits.
- **How:** rolling medians of boot time, idle CPU/RAM, temperatures, error counts; warn only on deviations (for example > 2× median).
- **Dependencies:** watch database.
- **Compatibility:** all.
- **Privacy:** local.
- **Difficulty:** S. **Performance:** none.
- **Acceptance test:** a PC that always idles at 30% is not flagged; a jump from 5% to 40% is.

**I6. Recurrence escalation ("why does it keep coming back")**
- **Problem:** repeating a quick fix hides the real cause.
- **How:** A4 plus a cause search: after 3 recurrences, look for a driver change (I1), hardware errors and power-saving settings.
- **Difficulty:** S. **Acceptance test:** third recurrence shows "deeper cause" findings.

**I7. Independent verification engine**
- **Problem:** "command ran" ≠ "fixed".
- **How:** E1 as a framework: each repair declares a functional probe that differs from the detection check.
- **Difficulty:** M. **Acceptance test:** fake-success scenarios are all caught.

**I8. Driver regression rollback**
- **Problem:** a new driver breaks Wi-Fi, sound or the display.
- **Why others fall short:** Device Manager's "Roll back" is hidden and per device.
- **How:** detect the driver installed just before the problem (I1); reinstall the previous package from DriverStore with `pnputil /add-driver /install`; verify with E1; keep a record to undo.
- **Dependencies:** pnputil (built in).
- **Privacy:** none.
- **Difficulty:** M–L. **Performance:** 10–60 s.
- **Acceptance test:** in the Windows Sandbox self-test, the previous package becomes active.

**I9. USB flakiness detective**
- **Problem:** random mouse or drive disconnects.
- **How:** Kernel-PnP churn per device + hub; check the USB selective-suspend setting; suggest another port (hardware) or turn suspend off (software, with rollback).
- **Difficulty:** S. **Acceptance test:** 20 disconnects/day → device named, fix offered.

**I10. Thermal ramp test**
- **Problem:** "laptop gets slow when warm".
- **How:** C4: controlled 30 s load; measure the curve of processor performance %; dust/fan vs power plan vs normal.
- **Difficulty:** M. **Performance:** 30 s.
- **Acceptance test:** simulated curves are classified correctly.

**I11. Charger and power-path doctor**
- **Problem:** battery drains while plugged in.
- **How:** C3 plus battery report; tells the user the charger is too weak or the battery worn.
- **Difficulty:** S. **Acceptance test:** discharging while AC-online → finding.

**I12. Boot autopsy**
- **Problem:** slow start-up with no idea why.
- **How:** D1 events name the program, driver or service and its delay; link to disable-startup or update-driver repairs.
- **Difficulty:** S. **Acceptance test:** top delay named with ms matching the event.

**I13. Crash-safe repair journal**
- **Problem:** power loss or a crash mid-repair leaves half-done changes.
- **How:** E4.
- **Difficulty:** M. **Acceptance test:** an interrupted repair is detected at next start.

**I14. Information-gain interview**
- **Problem:** vague complaints.
- **How:** A6: offline decision questions that split candidate causes; no AI needed.
- **Difficulty:** M. **Acceptance test:** ≤ 2 questions average on the test set.

**I15. Allow-listed research with an action firewall**
- **Problem:** unknown problems.
- **How:** F4: research is free text, but actions are limited to catalogued repairs. Every result shows its source.
- **Difficulty:** M. **Acceptance test:** no downloaded text ever reaches the runner (test).

**I16. Case export for technicians with redaction**
- **Problem:** handing a case over.
- **How:** extends the existing technician report: findings, timeline (I1), tests run, repairs, all redacted.
- **Difficulty:** S. **Acceptance test:** the report contains no user or computer names.

**I17. Sandbox-proved generic repairs**
- **Problem:** confidence that a repair script is safe.
- **How:** run each new repair in the existing Windows Sandbox self-test before release (developer side, not end user).
- **Difficulty:** S. **Acceptance test:** CI or manual sandbox run passes for all new repairs.

---

## 4. Architecture weaknesses (from the code) and verdicts

| Weakness | Evidence | Needed? | Verdict |
|---|---|---|---|
| Verification is not independent | `_verify` re-runs the detection check; only 31 of 94 repairs have custom verify | **Yes** | Add a functional probe per repair (I7). Biggest accuracy gain |
| No reasoning across findings | `score()` treats findings separately | **Yes** | Add a small cause→effect rule table (A1). No heavy framework |
| Snapshot-only diagnosis | Checks see "now"; history has only 3 trend types | **Partly** | Store a few series (SMART, battery, boot, Wi-Fi). Polling is enough; no event-driven service |
| One PowerShell process per check | `executor.run` spawns `powershell.exe` each time (~0.3–1 s) | Maybe | Measure first. A persistent PowerShell host would save time but adds failure modes. Keep for now |
| Event-driven monitoring / background service | Polling loop every 15 min in the user session | **No** | A Windows service needs admin install and enlarges the attack surface. The opt-in user-session watcher is enough; only the Wi-Fi recorder needs 30 s sampling |
| Plugin engine | Modules are imported in `modules/__init__.py` | **No** | The registry is already modular (each module adds `CHECKS`/`REPAIRS`). External plugins would allow unreviewed code, against the safety rules |
| Local knowledge database | KB is static JSON; history in SQLite | **Small yes** | Add a case table in the existing SQLite (F2), not a new database |
| Native Windows integration | All via PowerShell + a little C# in scripts | **No** | Fine for a diagnostic tool; native code adds build complexity |
| Orchestrator | `engine.diagnose` chooses checks by category and symptom | **Small yes** | Add repair plans (E3) and a recurrence rule (A4) inside the engine; no new layer |
| Crash safety of repairs | No journal; an interrupted repair leaves no record | **Yes** | Add E4 |
| UI file size | 1,498 lines in one file | Later | Split pages when they are next changed; not urgent |
| Tests are simulated | 185 tests use fakes; few real-PC runs | **Yes** | Real-world test plan (FEATURE_STATUS) and a Sandbox run of repairs |

---

## 5. Prioritised roadmap

The ranking weighs usefulness, accuracy, reliability, feasibility, low performance cost, low security risk and low maintenance.

### Essential (do first)
1. **I7 / E1:** independent verification for every repair.
2. **A1:** cross-finding root cause.
3. **D1 / I12:** boot culprit naming.
4. **B1 + B2 / I3:** network fault locator.
5. **I1:** change timeline.
6. **E2:** explain-before-repair card.
7. **A4 / I6:** recurrence escalation.
8. **E4:** crash-safe repair journal.
9. **The earlier agreed batch:** START helper, one-YES fix, install only when no Windows exists, disk split, boot-menu recovery, Windows.old copy-back.

### High-value advanced
10. **C7 / I8:** driver timeline and rollback.
11. **I2:** proof-of-sound test.
12. **C1:** SMART trend.
13. **C2 + C3 / I11:** battery and charger.
14. **C5:** memory pressure.
15. **C6 / I9:** USB churn.
16. **D3:** Windows Update decoder.
17. **D4:** app crash grouping.
18. **B5 / B6 / B7:** DHCP, adapter flapping, adapter power saving.
19. **A3:** event-log spikes.
20. **F2:** case base.
21. **F4 / I15:** allow-listed online research.
22. **A7:** evidence trail.

### Experimental
23. **B3 / I4:** Wi-Fi flight recorder.
24. **C4 / I10:** thermal ramp.
25. **I5:** baseline.
26. **A6 / I14:** information-gain interview.
27. **F3:** constrained local AI planner.
28. **F5:** two-method diagnosis.
29. **B4:** channel congestion.
30. **E5:** hash-chained history.
31. **D5:** cleanup advisor.
32. **A5:** session diff.

### Should NOT be implemented
| Feature | Why not |
|---|---|
| Registry "cleaner" | No measurable benefit; real risk of breaking Windows |
| Third-party driver downloader | Malware and wrong-driver risk; Windows Update and maker sites only |
| "RAM booster" / memory optimiser | Makes performance worse; fake value |
| Disabling or excluding Defender / Firewall / UAC | Against the safety rules |
| Running AI-generated or downloaded scripts | Against "never execute unknown scripts" |
| Automatic Windows reset or reinstall when Windows exists | Against the rules; only guided, only when no Windows is found |
| Kernel driver for temperatures and fans | On Microsoft's vulnerable-driver blocklist; flagged by Defender |
| Cloud telemetry upload | Privacy; the product is local-only |
| Overclocking / undervolting | Hardware risk |
| Auto-deleting Windows.old or personal files | Data-loss risk |

---

## 6. Decisions (product requirements, given December 2026)
1. **Admin rights:** ask Windows for elevation only for the repair step that needs it; never run the whole app as administrator.
2. **Background monitoring:** off by default; the user can turn it on, pause it or stop it; the app shows what is monitored.
3. **Internet use:** permission before each online research or network-testing session; research limited to Microsoft and official device-maker sites at first.
4. **Local AI:** optional; may analyse results, explain causes and recommend safe catalogue actions; never generates or runs repair code.
5. **Driver rollback:** explicit confirmation, recovery point where supported, previous state recorded, independent verification.
6. **Users:** home users by default; optional Technician Details mode.

## 7. Phase log
- **Phase 1 (1.10.0):** independent repair verification and the explain-before-repair card. Details and test status in FEATURE_STATUS.md.
- **Phase 2 (1.11.0):** root cause across findings (A1) and the crash-safe repair journal (E4). Details in FEATURE_STATUS.md.
- **Phase 3 (1.12.0):** network fault locator (B1 + B2 / I3) and permission for network tests (decision 3). Details in FEATURE_STATUS.md.
- **Phase 4 (1.13.0):** monitoring off by default with pause/stop and a list of what is checked (decision 2), named start-up delays, change timeline. Details in FEATURE_STATUS.md.
- **Phase 5 (1.14.0):** driver rollback per decision 5 (explicit yes, restore point, recorded previous driver, independent check). Details in FEATURE_STATUS.md.
- **Phase 6 (1.15.0):** online research per decision 3 (permission each time, Microsoft + official makers only, catalogue-only fixes). Details in FEATURE_STATUS.md.
- **Phase 7 (1.16.0):** optional local AI per decision 4 (explains and recommends catalogue repairs; guarded; never generates or runs code). Details in FEATURE_STATUS.md.
