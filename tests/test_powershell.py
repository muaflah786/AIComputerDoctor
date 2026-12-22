"""Static validation of every PowerShell script and C# type that ships with the application.

Requires PowerShell 7 (pwsh) on the test machine; set AICD_PWSH to its path (any OS).
Checks: (1) every script parses without errors when wrapped in the execution envelope,
(2) no PowerShell 7-only syntax or parameters (target is Windows PowerShell 5.1),
(3) every embedded C# interop type compiles, (4) the execution envelope behaves correctly.
"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from aicd.core.executor import build_script
from aicd.modules import CHECKS, REPAIRS

PWSH = os.environ.get("AICD_PWSH")


def all_scripts():
    from aicd.modules.display import BLINK_EXTERNAL, BLINK_PANEL
    from aicd.monitor.health import SNAPSHOT_SCRIPT
    out = {"screen_test:panel": BLINK_PANEL, "screen_test:external": BLINK_EXTERNAL}
    for c in CHECKS.values():
        out[f"check:{c.id}"] = c.script
    for r in REPAIRS.values():
        out[f"repair:{r.id}"] = r.script
        if r.backup_script:
            out[f"backup:{r.id}"] = r.backup_script
        if r.rollback_script:
            out[f"rollback:{r.id}"] = r.rollback_script
    out["monitor:snapshot"] = SNAPSHOT_SCRIPT
    from aicd.monitor.watch import STARTUP_SCRIPT, TOAST_SCRIPT
    out["watch:toast"] = TOAST_SCRIPT
    out["watch:startup"] = STARTUP_SCRIPT
    from aicd.modules.system import SNAPSHOT_SCRIPT as RP
    out["engine:snapshot"] = RP
    from aicd.install import SHORTCUT_SCRIPT
    out["install:shortcuts"] = SHORTCUT_SCRIPT
    from aicd.sandbox import SCENARIOS
    for sc in SCENARIOS:
        out[f"sandbox:{sc.expect}"] = sc.break_script
    try:
        from aicd.ui.app import VOICE_SCRIPT
        out["ui:voice"] = VOICE_SCRIPT
    except ImportError:  # tkinter not installed on this test machine
        pass
    return out


PS7_ONLY = [
    (r"-Parallel\b", "ForEach-Object -Parallel"),
    (r"-AsHashtable\b", "ConvertFrom-Json -AsHashtable"),
    (r"-AsByteStream\b", "Get-Content -AsByteStream"),
    (r"ConvertFrom-Json\s+-Depth", "ConvertFrom-Json -Depth"),
    (r"\$PSStyle", "$PSStyle"),
    (r"-SkipCertificateCheck", "-SkipCertificateCheck"),
    (r"Join-Path(?:[ \t]+(?!-)[^\s();{}|]+){3,}", "Join-Path with more than two parts"),
]

AST_PROBE = r"""
$ErrorActionPreference = 'Stop'
$result = @{}
foreach ($f in Get-ChildItem -Path $args[0] -Filter *.ps1) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$tokens, [ref]$errors)
    $issues = @()
    foreach ($e in $errors) { $issues += ('parse: ' + $e.Message + ' @line ' + $e.Extent.StartLineNumber) }
    $ps7 = @('TernaryExpressionAst', 'PipelineChainAst')
    $bad = $ast.FindAll({ param($n) $ps7 -contains $n.GetType().Name }, $true)
    foreach ($b in $bad) { $issues += ('ps7-only syntax: ' + $b.Extent.Text) }
    foreach ($t in $tokens) { if (@('QuestionQuestion', 'QuestionDot', 'QuestionLBracket', 'QuestionQuestionEquals') -contains [string]$t.Kind) { $issues += ('ps7-only operator ' + $t.Text + ' @line ' + $t.Extent.StartLineNumber) } }
    $result[$f.BaseName] = $issues
}
$result | ConvertTo-Json -Depth 4 -Compress
"""


@unittest.skipUnless(PWSH and Path(PWSH).exists(), "set AICD_PWSH to a PowerShell binary to run these tests")
class PowerShellTests(unittest.TestCase):
    def test_scripts_parse_and_are_ps51_compatible(self):
        from aicd.core.shell import Sh
        scripts = {k: v for k, v in all_scripts().items() if v and not isinstance(v, Sh)}
        names = {}
        with tempfile.TemporaryDirectory() as d:
            for i, (name, body) in enumerate(scripts.items()):
                names[f"s{i}"] = name
                Path(d, f"s{i}.ps1").write_text(build_script(body, {"x": 1}, {"y": 2}), encoding="utf-8")
            probe = Path(d, "probe.ps1.txt")
            probe.write_text(AST_PROBE, encoding="utf-8")
            out = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command",
                                  f"& ([scriptblock]::Create((Get-Content -Raw '{probe}'))) '{d}'"],
                                 capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr)
        result = json.loads(out.stdout)
        problems = {names[k]: v for k, v in result.items() if v}
        self.assertEqual(problems, {}, "PowerShell problems found")
        for name, body in scripts.items():
            for pat, what in PS7_ONLY:
                self.assertIsNone(re.search(pat, body), f"{name} uses {what}")

    def test_csharp_types_compile(self):
        from aicd.modules.audio import CORE_AUDIO_CS
        from aicd.modules.display import DDC_CS, DISPLAY_CS
        from aicd.modules.input_devices import INPUT_API_CS
        for name, src in (("audio", CORE_AUDIO_CS), ("display", DISPLAY_CS), ("input", INPUT_API_CS),
                          ("ddc", DDC_CS)):
            with self.subTest(type=name), tempfile.NamedTemporaryFile("w", suffix=".cs", delete=False) as fh:
                fh.write(src)
                path = fh.name
            try:
                out = subprocess.run([PWSH, "-NoProfile", "-Command", f"Add-Type -TypeDefinition (Get-Content -Raw '{path}'); 'compiled'"],
                                     capture_output=True, text=True, timeout=120)
                self.assertIn("compiled", out.stdout, out.stderr)
            finally:
                os.unlink(path)
            # C# 5 compatibility (Windows PowerShell 5.1 compiles with the .NET Framework C# 5 compiler)
            for pat, what in ((r"\$\"", "string interpolation"), (r"\?\.", "null-conditional"), (r"\bout var\b", "out var"),
                              (r"=>\s*[^{]*;\s*$", "expression-bodied member"), (r"nameof\(", "nameof")):
                self.assertIsNone(re.search(pat, src, re.M), f"{name}: C# 6+ feature {what}")

    def test_envelope(self):
        os.environ["AICD_PWSH"] = PWSH
        from aicd.core.executor import PowerShellRunner
        r = PowerShellRunner()
        res = r.run("Write-Output 'noise'; @{ a = $P.text; n = @($P.list).Count; b = $B.k }",
                    {"text": "'; Remove-Item C:\\ -Recurse; '", "list": [1]}, backup={"k": "v"})
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data, {"a": "'; Remove-Item C:\\ -Recurse; '", "n": 1, "b": "v"})
        res = r.run("throw 'boom'")
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "boom")
        res = r.run("Start-Sleep -Seconds 10", timeout=2)
        self.assertTrue(res.timed_out)
        res = r.run("$exe = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName; "
                  "$x = Get-AicdNative $exe @('-NoProfile', '-Command', 'exit 3'); @{ code = $x.code }")
        self.assertEqual(res.data, {"code": 3})


if __name__ == "__main__":
    unittest.main()
