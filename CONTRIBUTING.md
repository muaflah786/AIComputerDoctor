# Contributing

Thank you for helping. You do not need to be a programmer: **telling us about a problem the doctor missed is the most useful
contribution**. Use the "Problem not solved" form and write the sentence you typed.

## Set up
Python 3.8 or newer. There is nothing to install.

```
git clone https://github.com/muaflah786/AIComputerDoctor
cd AIComputerDoctor
python run.pyw
python -m unittest discover -s tests -t .
```

The tests use a simulated computer and change nothing on yours. They also run on Linux and macOS.

## Add a check or a repair
Look at `aicd/modules/everyday.py` for short examples.

1. A **check** is a PowerShell script that only reads, plus a Python function that turns its answer into findings.
2. A **repair** is a fixed script. It must
   - save the old value and be able to put it back, whenever that is possible;
   - ask first if it needs administrator rights or interrupts something;
   - never delete personal files, format a disk or weaken security.
3. Add what people type to `aicd/nlp/knowledge_base.json`.
4. Add a healthy example to `tests/fakes.py`, and tests for: found, repaired, and *a repair that changes nothing is not called a success*.
5. Run `python tools/gen_catalogue.py`.

## Rules
- **Never claim something was tested on a real computer if it was simulated.** Say how you tested it.
- Standard library only, and Windows PowerShell 5.1 syntax.
- Do not test repairs on a computer you need. Every pull request runs them on GitHub's own throwaway Windows machines.
