# PyInstaller build specification. Build on Windows with build_exe.bat
# -*- mode: python ; coding: utf-8 -*-
block_cipher = None

a = Analysis(
    ['run.pyw'],
    pathex=['.'],
    binaries=[],
    datas=[('aicd/nlp/knowledge_base.json', 'nlp'), ('aicd/assets', 'assets')],
    hiddenimports=['tkinter', 'sqlite3'],
    excludes=['numpy', 'pandas', 'matplotlib', 'PIL', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='AIComputerDoctor',
    icon='aicd/assets/icon.ico',
    console=False,
    uac_admin=False,
    version=None,
)

# Console program for the USB Recovery Doctor (Windows PE has no use for a window-only program)
b = Analysis(
    ['run_recovery.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[],
    excludes=['tkinter', 'numpy', 'pandas', 'matplotlib', 'PIL', 'pytest'],
    noarchive=False,
)
pyz_pe = PYZ(b.pure, b.zipped_data, cipher=block_cipher)
exe_pe = EXE(
    pyz_pe, b.scripts, [],
    exclude_binaries=True,
    name='AIComputerDoctorPE',
    icon='aicd/assets/icon.ico',
    console=True,
    uac_admin=False,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, exe_pe, b.binaries, b.zipfiles, b.datas,
               strip=False, upx=False, name='AIComputerDoctor')
