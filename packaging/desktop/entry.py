"""Entry point of the installed desktop status app (PyInstaller); the same as `python -m batonworks.desktop`."""
from batonworks.desktop.cli import main

raise SystemExit(main())
