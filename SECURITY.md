# Security policy

This program can change Windows settings with administrator rights, so security reports are taken seriously.

**Please do not open a public issue for a security problem.** Use
[Report a vulnerability](https://github.com/muaflah786/AIComputerDoctor/security/advisories/new). Include the version, the steps,
and what an attacker could do.

Fixes are made for the newest release only.

## What the program promises
- It never runs scripts or commands taken from the internet or from an AI model.
- It never switches off Windows security, bypasses a password, or activates Windows without a licence.
- It sends nothing without asking: no accounts, no telemetry.
- Every repair is in the source code, listed in [the catalogue](docs/CATALOGUE.md). Anything that breaks one of these promises
  is a security bug.

## Checking a download
Each release has a `SHA256SUMS.txt`. In PowerShell: `Get-FileHash .\<file>.zip`. The programs are not code-signed yet.
