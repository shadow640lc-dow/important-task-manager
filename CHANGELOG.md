# Changelog

## [1.2.5] - 2026-11-29

### Added

- Compact layout: below a 940px window width the sidebar hides and a
  filter dropdown appears next to the search box, giving the task list
  the full width.

## [1.2.4] - 2026-11-29

### Changed

- Long task titles are shortened with an ellipsis so the task list never
  needs a horizontal scrollbar; priority, due date and bill/recurring
  marks always keep their space.

### Fixed

- The window can be made much smaller without text clipping: the action
  buttons sit in two shorter-labelled rows, the header no longer forces a
  wide window, the sidebar stats are compact, and the calendar keeps a
  usable minimum size. The minimum is now about 823x670 instead of
  1342x644, and the default window is clamped to the screen.

## [1.2.3] - 2026-11-29

### Added

- Linux `.deb` package published with each release: installs the binary
  under `/usr/lib/important-task-manager`, symlinks it into `/usr/bin`, and
  adds the desktop entry, icon and documentation. Depends on the Qt runtime
  libraries and recommends `libnotify-bin` for reminders.

## [1.2.2] - 2026-11-29

### Added

- Windows installer built with Inno Setup and published next to the
  portable zips: per-user install, Start Menu shortcut, optional desktop
  icon and an uninstall entry, with tasks kept in `%LOCALAPPDATA%`.

## [1.2.1] - 2026-11-29

### Added

- Mark a bill paid with one click from the calendar agenda; a monthly
  bill creates next month's occurrence immediately.
- UNDO PAID reverses that: it reopens the bill and removes the next
  month's copy if the payment had created one.

## [1.2.0] - 2026-11-29

### Added

- Calendar tab that marks every day with tasks or bills, lists the
  selected day's agenda, and sums the unpaid bills for the month being
  shown; it refreshes whenever tasks change.
- Bills: a task can be flagged as a bill with an amount, appears in a
  dedicated view and the sidebar total, and reminds once a day starting
  three days before its due date. Bills can repeat monthly on their due
  day; completing one creates next month's bill with the same details,
  and a monthly bill left unpaid advances to the next month on its own
  when its date passes, resetting the reminder for the new cycle.

## [1.1.0] - 2026-11-21

### Added

- About dialog showing the app version and a link to the project page.

## [1.0.0] - 2026-11-21

First public release.

### Added

- Desktop task manager with priorities, due dates and optional due times.
- Nine filter views, full-text search, four sort orders.
- Recurring tasks (daily, weekly, monthly) with automatic roll-forward and
  month-end clamping.
- Desktop reminders with per-occurrence deduplication.
- Edit dialog, reopen, bulk clear completed, JSON and CSV export.
- Persisted window size, filter and reminder preferences.
- Keyboard shortcuts for new task, search, edit, delete and refresh.

### Changed

- Task data now lives in the per-user application data directory instead of
  next to the source code, so installed builds can save. A database from an
  older checkout is migrated automatically on first launch.
- Notifications now work on macOS (osascript) and Windows (PowerShell toast)
  as well as Linux (notify-send), and a missing notifier reports an
  actionable message instead of failing silently.
- SQLite connections are closed after every operation and use WAL mode with
  a busy timeout, so repeated use no longer leaks file handles.

### Packaging

- `pyproject.toml` with an `important-task-manager` entry point.
- PyInstaller spec, Linux desktop entry and icon.
- GitHub Actions CI (lint + tests on Linux, macOS and Windows) and a tagged
  release workflow that publishes standalone binaries.
