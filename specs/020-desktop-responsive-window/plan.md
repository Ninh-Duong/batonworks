# Implementation Plan: Resizable batonworks Status window

**Spec**: [spec.md](spec.md) · **Branch**: `feat/020-desktop-responsive-window`

## Design

A grid holds the window. Column 0 is the Hub card, the navigation card and the action card. The page area (a stack of three scroll areas) sits between them in a narrow window and in column 1 of a wide one, so a breakpoint moves one widget. The overview moves its cards between one and two columns.

- `desktop/shell.py` (new): `NavCard`, `ScrollPage`, `OverviewPage`, `fit_rect` (pure), and `ShellMixin` (pages, breakpoints, full screen, shortcuts, saved geometry).
- `desktop/widgets.py`: `Row` and `ElidedLabel` cut text to their own width in `resizeEvent`; `Card` has no width.
- `desktop/mini.py`: compact mode swaps the whole body for the bar. Only the bar uses `SetFixedSize`.
- `desktop/prefs.py`: `window_rect` (`[x, y, width, height]`) and `maximized`.
- `desktop/theme.py`: breakpoints, rail width, minimum and first size.

## Plan check (AGENTS.md)

Everything stays in `src/batonworks/desktop/`; sizes only in `theme.py`; UI text only in the locale files; functions of at most 50 lines; tests run on Qt's offscreen platform; `docs/desktop-app.md` changes with the code. No new dependency and no Hub change.
