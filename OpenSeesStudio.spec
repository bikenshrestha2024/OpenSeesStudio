# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build definition for OpenSees Studio."""

block_cipher = None

hidden = [
    "openseespy",
    "openseespywin",
    "openseespywin.opensees",
    "app.aluminum_design",
    "app.analysis_child",
    "app.concrete_design",
    "app.console",
    "app.design_dialogs",
    "app.help_dialog",
    "app.moving_load_dialog",
    "app.renumber",
    "app.scriptmodel",
    "app.steel_design",
    "app.steel_design_dialog",
    "app.tablecopy",
    "app.tcl",
    "app.timber_design",
    "app.wizard_dialog",
]

excludes = [
    "tkinter", "unittest", "pydoc", "doctest", "pytest",
    "matplotlib", "scipy", "pandas", "PIL", "setuptools", "pip",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQml",
    "PySide6.QtQuick3D", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DAnimation",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtPositioning", "PySide6.QtSerialPort", "PySide6.QtBluetooth",
    "PySide6.QtNfc", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtHelp",
    "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtSensors", "PySide6.QtSpatialAudio",
    "PySide6.QtStateMachine", "PySide6.QtTextToSpeech", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtDBus",
]

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=[],
    datas=[("app/assets/hysteresis", "app/assets/hysteresis"),
           ("LICENSE.txt", "."),
           ("NOTICE.md", "."),
           ("DISCLAIMER.md", "."),
           ("THIRD_PARTY_NOTICES.md", "."),
           ("CONTRIBUTING.md", "."),
           ("licenses", "licenses")],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpenSeesStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/opensees_studio.ico",
    version="assets/version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="OpenSeesStudio",
)
