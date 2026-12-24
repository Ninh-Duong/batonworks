# Feature Specification: Resizable batonworks Status window

**Feature Branch**: `feat/020-desktop-responsive-window` (spec folder `020-desktop-responsive-window`)
**Created**: `2026-12-24`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer request of 2026-12-24: the app has no full screen and no dynamic size; review its UI and improve it. Opening another tab (Settings) must hide the data of the default view.

## 1. Problem

The window is locked to its content: a fixed 320 px column, no maximize button, no scrolling. Settings and AI accounts are cards inserted into that column, so the overview stays visible under them and the window grows past a 1080p screen (about 1039 px with the Appearance tab, on 1032 px of work area). The Config tab needs 364 px and is cut at 320 px.

## Clarifications

### Session 2026-12-24

- Q: Which layout when the window is wide? → A: A side rail with the navigation, and one page of content.
- Q: Only sizing, or the UI findings too? → A: Both.
- Q: Glass on a large window? → A: Keep it at every size. Resize smoothness is measured and reported, not changed silently.

## 2. Requirements

- **FR-001** The window can be resized, maximized and shown in full screen (F11 or its button; Esc leaves full screen).
- **FR-002** One page shows at a time, at every size: Overview (children, waiting runs, AI clients, updates), Accounts, or Settings with only its open tab. The Hub state, the navigation and the footer always show.
- **FR-003** Below 640 px the window is one column with icon navigation in the Hub card. From 640 px a side rail holds the navigation. From 1008 px the overview has two columns. Accounts and Settings are at most 640 px wide.
- **FR-004** Each page scrolls on its own and keeps its scroll position.
- **FR-005** Long text is cut to the width it really has, and is shown whole again when the window grows.
- **FR-006** The position, the size and the maximized state are remembered and always restored onto a connected screen. Full screen is not remembered. A first start opens at 1040 x 680, or less on a smaller screen.
- **FR-007** The mini bar works as before, and returning from it restores the size, the maximized state and the page.
- **FR-008** Ctrl+1, Ctrl+2 and Ctrl+3 open the three pages.
- **FR-009** The Overview entry shows how many runs wait for the user.
- **FR-010** A clickable row works with the keyboard and shows its focus; section headings are at least 9 pt; icon-only buttons have accessible names.
- **NFR-001** A refresh that finds nothing new redraws nothing; a resize moves cards only when it crosses a breakpoint.

## 3. Acceptance criteria

- **AC-1** Opening Settings or Accounts hides every overview card, also after new data arrives.
- **AC-2** The layout changes at 639/640 and 1007/1008 px and nowhere else.
- **AC-3** Maximized, then mini bar, then the full window: maximized again.
- **AC-4** A saved position on a screen that is gone opens on a screen that exists.
- **AC-5** Screenshots at three sizes, two languages and two themes show no clipped control.

## 4. Out of scope

New colors, a tray icon, log or chart pages, and moving the plan/diff review into the main window.
