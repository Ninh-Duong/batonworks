# Implementation Plan: The Chat page looks like the chat of a code editor

**Spec**: [spec.md](spec.md) · **Branch**: `feat/024-chat-ide-look`

## Design

```
Agent v                      + H     header: who answers, new chat, history
              .----------------.
              | question       |     conversation: one document, no frame
              '----------------'
~> tool · tool x2
answer
31.2k in · 214 out · 12 s · Copy
.--------------------------------.
| Ask about data, code, logs ... |   composer: the only input
| Model v  Effort v  Plans v   > |
'--------------------------------'
Limits: 5h 32% · 7d 12%              status line
```

- `desktop/chat_view.py` (new, no Qt): `ChatView`, `ChatActions`, and the text of the limits, out of `chat_page.py`, so the composer and the page share them without a cycle.
- `desktop/chat_transcript.py` (new): `Transcript`, out of `chat_page.py`. It keeps one document (a selection spans messages, a streaming answer replaces only itself). A block property names the panel a block stands on, and `paintEvent` draws the panels of the blocks that show.
- `desktop/chat_composer.py` (new): `Picker` (a flat Fluent `ComboBox` that cuts its text), `QuestionBox`, `Composer`.
- `desktop/chat_page.py`: the header, `ApprovalPanel`, and the order of the parts.
- `desktop/shell.py`: the recent chats in `NavCard`; `_fit_frame` hides what a narrow Chat page does not need.
- `desktop/theme.py`: the solid card is `canvas`, everything raised on it is `surface`. On `surface` the dark `blue` has 4.29:1, on `canvas` 4.75:1.

## Findings (Qt 6, measured 2026-12-28)

- `insertMarkdown` merges the first block into the block at the cursor: a list there leaves an empty line, and code or a heading loses its format. Inserted behind a placeholder paragraph that is deleted afterwards, every kind keeps it.
- Markdown code is unbreakable by default, so one long line of SQL scrolls the whole conversation sideways.
- `QPushButton` does not cut its text; `initStyleOption` can.

## Plan check (AGENTS.md)

`desktop` imports no other part, the Hub is not touched, and there is no new dependency. UI text only in the locale files, colors only from the palettes. The design rules in `docs/desktop-app.md` change with the code.
