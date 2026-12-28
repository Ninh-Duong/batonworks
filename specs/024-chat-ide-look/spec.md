# Feature Specification: The Chat page looks like the chat of a code editor

**Feature Branch**: `feat/024-chat-ide-look` (spec folder `024-chat-ide-look`)
**Created**: `2026-12-28`
**Status**: `Implemented`
**Author**: Claude (agent), for the batonworks maintainer
**Input**: Maintainer feedback of 2026-12-28 on the Chat page of v0.24.0: "why are there two inputs here?", then "the UI is hard to look at; design it as a small IDE, like other code editors, because this is hard to understand".

## 1. Problem

- The conversation is drawn by a Fluent text field, with its frame and its focus line, so it looks like a second input.
- In the maintainer's window (400 x 493) the conversation is 116 px high, and 58 px in the smallest window: four rows of controls and two cards of the frame take the rest.
- The choices (agent, model, effort, plan mode) stand in three places, none of them where the question is typed.
- With the card opacity at 0 % the text lies on the blurred desktop.

## Clarifications

### Session 2026-12-28

- Q: Which layout? → A: A chat panel as in VS Code or Cursor, with one input; a wide window also lists the recent chats in the side rail. No database tree or result pane.
- Q: Which background? → A: The Chat page is solid; every other page keeps the user's glass.

## 2. Requirements

- **FR-001** Exactly one widget of the page looks like an input: the composer at the bottom. It holds the question, the model, the effort, the plan mode, and Send, which becomes Stop while the agent works. It grows with the text from one line to eight.
- **FR-002** The conversation has no frame. A question stands on a panel, the answer is plain text, and the tools an answer used are one muted line. Code has a panel and a code font; tables, headings, lists and quotes keep their format, also as the first thing in an answer.
- **FR-003** Each finished answer has **Copy**, which copies its Markdown.
- **FR-004** A chat without messages shows what the page is for, its keys, and three example questions. An example fills the composer and is not sent.
- **FR-005** The agent is chosen at the top of the panel. Choosing another one in a started chat starts a new chat with it.
- **FR-006** The Chat page is solid in both themes, whatever the glass settings are. Text and links on it have a contrast of at least 4.5:1, and the edge of the composer 3:1.
- **FR-007** In a narrow window the Chat page hides the footer card and the Hub's mode while the Hub runs and nothing went wrong. Both are back as soon as the Hub is not running or an action failed.
- **FR-008** In a wide window the side rail lists the recent chats while the Chat page shows; a click, or Enter, opens one. The list is disabled while the agent works.
- **FR-009** The text column is at most 720 px wide and centered.
- **FR-010** Ctrl+N starts a new chat. Every control works from the keyboard and shows its focus.
- **FR-011** What spec 023 says about data stays: no HTML, no image or file is loaded, no link opens, and writes wait for the user.

## 3. Out of scope

A database tree, a result pane, opening files, attachments, renaming or searching chats, and any change in the Hub.

## 4. Success criteria

- **SC-001** At 400 x 493 the conversation is at least twice as high as in v0.24.0 (116 px), and at 400 x 420 at least 150 px (58 px).
- **SC-002** Screenshots in both languages and themes, narrow, medium and wide, show no cut or overlapping control.
