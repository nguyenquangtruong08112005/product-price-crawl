# Run from project root:
#   pyinstaller build/app.spec --clean

from pathlib import Path


project_root = Path(SPECPATH).parent

a = Analysis(
    [str(project_root / "app.py")],
    pathex=[str(project_root), str(project_root / "src")],
    binaries=[],
    datas=[
        (str(project_root / "ms-playwright"), "ms-playwright"),
        (str(project_root / ".env.example"), "."),
        (str(project_root / "LICENSE"), "."),
        (str(project_root / "RELEASE.md"), "."),
        (str(project_root / "docs" / "demo-flow.md"), "docs"),
        (str(project_root / "docs" / "release-checklist.md"), "docs"),
    ],
    hiddenimports=["customtkinter"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ProductPriceCrawler",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="ProductPriceCrawler",
)
