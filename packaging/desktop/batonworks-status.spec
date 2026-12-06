# PyInstaller spec for the desktop status app. Run it through scripts/build_desktop.py, not by hand.
#
# The app imports only batonworks.desktop (tests/desktop/test_desktop_client.py enforces it), so the bundle holds
# the app, Qt (QtCore, QtGui, QtWidgets), the two locale files, and the package metadata (the version), and
# nothing of the Hub.
import os
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

ROOT = Path(SPECPATH).resolve().parents[1]
LOCALES = ROOT / "src" / "batonworks" / "desktop" / "locales"
# i18n.LOCALES_DIR resolves to batonworks/desktop/locales inside the bundle, as it does in the checkout.
LOCALE_DEST = "batonworks/desktop/locales"

analysis = Analysis(
    [str(Path(SPECPATH) / "entry.py")],
    pathex=[str(ROOT / "src")],
    # The package metadata carries the version the app compares with the latest Release (desktop/update.py).
    datas=[(str(LOCALES / "en.json"), LOCALE_DEST), (str(LOCALES / "vi.json"), LOCALE_DEST), *copy_metadata("batonworks")],
    excludes=["tkinter", "unittest", "pydoc"],
    noarchive=False,
)
pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="batonworks-status",
    console=False,
    icon=os.environ.get("BATONWORKS_STATUS_ICON"),
)
COLLECT(exe, analysis.binaries, analysis.datas, name="batonworks-status")
