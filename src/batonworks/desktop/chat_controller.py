"""The chat of the status window: which agent answers, one question at a time, the writes it asks for, and the history.

Every slow step (finding the programs, reading models and limits, the agent's run, the Hub) runs on a worker and comes
back through the results queue as a `chat_…` result.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from http.client import HTTPException
from pathlib import Path
from typing import Any

from . import chat_agents, chat_runner
from .chat_agents import ChatAgent, Limit, Model
from .chat_runner import Event, Turn, TurnProcess, Usage
from .chat_store import ChatStore, Conversation, Message, data_folder
from .chat_view import ChatActions, ChatView, short_count
from .connection import hub_root
from .hub_api import WriteRequest


class ChatService:
    """The parts of the machine the chat uses; tests and screenshots pass their own."""

    agents = staticmethod(chat_agents.available)
    models = staticmethod(chat_agents.read_models)
    limits = staticmethod(chat_agents.read_limits)
    process = staticmethod(TurnProcess)

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder or data_folder()
        self.store = ChatStore(self.folder / "chats")

    def run(self, process: TurnProcess, agent: ChatAgent, turn: Turn, put: Callable[[Event], None]) -> int:
        """Run one turn to its end. Raises OSError when it cannot start."""
        root = hub_root()
        if root is None:
            raise OSError("The Hub has not recorded its folder")
        turn = replace(turn, other_servers=chat_agents.other_servers(agent))  # every time: the user may have added one
        argv, stdin = chat_runner.command(agent, turn, root)
        folder = chat_runner.prepare_folder(agent, self.folder / "chat-work", root)
        return process.run(argv, stdin, folder, agent.environment(), chat_runner.PARSERS[agent.id](turn.used), put)


class ChatMixin:
    """The Chat page of StatusWindow."""

    def _init_chat(self, service: Any, saved: dict[str, str]) -> None:
        # None: no service (tests, or a run that must not read the machine); the page then says that no agent was found.
        self.chat_service = service
        self.chat_view = ChatView(agents=None if service else (), agent=saved.get("agent", ""), model=saved.get("model", ""),
                                  effort=saved.get("effort", ""), auto=saved.get("mode") != "plan")
        self.chat = Conversation(self.chat_view.agent)
        self.chat_history: list[Conversation] | None = None
        self.chat_models: dict[str, tuple[Model, ...]] = {}
        self.chat_limits: dict[str, tuple[Limit, ...]] = {}
        self.chat_process: TurnProcess | None = None
        self.chat_started = 0.0
        self.chat_redraw = False
        self.chat_approvals: tuple[WriteRequest, ...] = ()
        self.chat_approved: list[str] = []  # tools approved while others still wait

    def _chat_actions(self) -> ChatActions:
        return ChatActions(choose=self.choose_chat, send=self.ask_chat, stop=self.stop_chat, new=self.new_chat,
                           history=lambda: self.chat_history or [], open=self.open_conversation, delete=self.delete_chat,
                           clear=self.clear_chats, decide=self.decide_chat)

    def _chat_job(self, kind: str, subject: str, action: Callable[..., Any], *args: Any) -> None:
        """Run `action` on a worker; `subject` is the agent or chat it is for, since the user may move on meanwhile."""
        def job() -> None:
            try:
                self.results.put((f"chat_{kind}", (subject, action(*args))))
            except (OSError, ValueError, KeyError, TypeError, HTTPException):  # an updated agent may answer in another shape
                self.results.put(("chat_failed", (subject, kind)))

        self.run_worker(job)

    # Opening the page

    def open_chat(self) -> None:
        """The system-wide key: the full window in front, with the cursor in the question box."""
        self.set_compact(False)
        if self.isMinimized():
            self.showNormal()
        self.show_page("chat")
        self.raise_()
        self.activateWindow()

    def load_chat(self) -> None:
        self.chat_page.composer.question.setFocus()
        if self.chat_service is None or self.chat_process is not None:
            return
        self._chat_job("agents", "", self.chat_service.agents)
        if self.chat_history is None:
            self._chat_job("history", "", self.chat_service.store.load_all)

    def show_chat_hotkey(self, active: bool) -> None:
        self._show_chat(hotkey_taken=not active)

    # Choices

    def _chat_agent(self) -> ChatAgent | None:
        return next((agent for agent in self.chat_view.agents or () if agent.key == self.chat_view.agent), None)

    def _chat_model(self) -> Model | None:
        return next((model for model in self.chat_view.models or () if model.id == self.chat_view.model), None)

    def _show_chat(self, **changes: Any) -> None:
        self.chat_view = replace(self.chat_view, **changes)
        self.render()

    def choose_chat(self, **choice: Any) -> None:
        if "agent" in choice:  # the agent holds the session, so another one means another chat
            self.open_conversation(Conversation(choice["agent"], self.chat_view.model, self.chat_view.effort))
        else:
            self._show_chat(**choice, notice="")
            self._settle_model()
        if "model" in choice:
            self._read_limits()  # Antigravity has limits per group of models
        self.save_timer.start()

    def _use_agent(self) -> None:
        """Show what is known of the chosen agent, and read its models once."""
        agent = self._chat_agent()
        known = self.chat_models.get(self.chat_view.agent)
        self._show_chat(models=known, limits=self.chat_limits.get(self.chat_view.agent))
        self._settle_model()
        if agent is not None and known is None:
            self._chat_job("models", agent.key, self.chat_service.models, agent)

    def _settle_model(self) -> None:
        """Keep the model and effort when the agent has them, else its first ones: the first effort is the fastest."""
        if not self.chat_view.models:
            return
        model = self._chat_model() or self.chat_view.models[0]
        effort = self.chat_view.effort if self.chat_view.effort in model.efforts else next(iter(model.efforts), "")
        self._show_chat(model=model.id, effort=effort)

    def _read_limits(self) -> None:
        agent, model = self._chat_agent(), self._chat_model()
        if agent is not None and model is not None and agent.id != chat_agents.CLAUDE:  # Claude Code sends them with an answer
            self._chat_job("limits", agent.key, lambda: (model.id, self.chat_service.limits(agent, model.title)))

    # Asking

    def ask_chat(self, prompt: str, *, new_question: bool = True) -> bool:
        """Start a turn. A new question ends every older request for a write; the message after an approval must not."""
        agent, model, view = self._chat_agent(), self._chat_model(), self._chat_view_now()
        if agent is None or model is None or not view.ready:
            return False
        chat = self.chat
        chat.agent, chat.model, chat.effort = agent.key, model.id, view.effort
        turn = Turn(prompt, model.id_for(view.effort), view.effort, chat.session_id, chat.used)
        chat.messages += [Message("user", prompt), Message("agent")]
        process = self.chat_process = self.chat_service.process()
        self.chat_started = self.clock()
        self.chat_approvals, self.chat_approved = (), []
        self._show_chat(begun=True, busy=True, activity="", notice="")
        self.run_worker(lambda: self._run_turn(process, agent, turn, "auto" if view.auto else "plan", new_question))
        return True

    def _run_turn(self, process: TurnProcess, agent: ChatAgent, turn: Turn, mode: str, new_question: bool) -> None:
        """Worker: `chat_done` always comes, with the exit code, or the locale key of what kept the agent from running."""
        outcome: int | str = "desktop.chat.error.hub"
        try:
            self.hub_store.start_chat_turn(mode, new_question)  # before every turn: a restarted Hub has forgotten the mode
            outcome = "desktop.chat.error.start"
            outcome = self.chat_service.run(process, agent, turn, lambda event: self.results.put(("chat_event", event)))
        except (OSError, ValueError, HTTPException):
            pass
        finally:
            self.results.put(("chat_done", outcome))

    def stop_chat(self) -> None:
        process = self.chat_process
        if process is not None:
            self.run_worker(process.stop)

    def _chat_event(self, event: Event) -> None:
        answer = self.chat.messages[-1]
        if event.kind == "session":
            self.chat.session_id = event.value
        elif event.kind == "text":
            answer.text += event.value
        elif event.kind == "tool":
            answer.tools.append(event.value)
            self._show_chat(activity=event.value)
        elif event.kind == "usage":
            self.chat.input_tokens += event.value.input
            self.chat.output_tokens += event.value.output
            answer.note = self._tokens_note(event.value)
        elif event.kind == "limits":
            self.chat_limits[self.chat.agent] = event.value
            self._show_chat(limits=event.value)
        elif event.kind == "error":
            answer.note = " · ".join(filter(None, (answer.note, event.value)))
        self.chat_redraw = event.kind in ("text", "tool") or self.chat_redraw

    def _draw_answer(self) -> None:
        """Once for all events read together: drawing a long answer takes longer than its next piece."""
        if self.chat_redraw:
            self.chat_redraw = False
            self.chat_page.show_last(self.chat.messages[-1])

    def _tokens_note(self, usage: Usage) -> str:
        return self.t("desktop.chat.note", input=short_count(usage.input), output=short_count(usage.output),
                      seconds=f"{self.clock() - self.chat_started:.0f}")

    def _chat_done(self, outcome: int | str) -> None:
        process, self.chat_process = self.chat_process, None
        answer, notice = self.chat.messages[-1], outcome if isinstance(outcome, str) else ""
        if process.stopped:
            answer.note = self.t("desktop.chat.stopped")
        elif process.timed_out:
            answer.note = self.t("desktop.chat.timedOut")
        elif outcome and not notice and not answer.note:
            answer.note = self.t("desktop.chat.failed", code=outcome)
        if process.stopped and not answer.text and len(self.chat.messages) == 2:
            self.chat.session_id = None  # stopped before the agent kept anything: there may be no session to go on with
        self._save_chat()
        self.chat_redraw = True
        self._show_chat(busy=False, activity="", used=self.chat.used, notice=notice or self.chat_view.notice)
        if not notice:
            self._chat_job("approvals", self.chat.id, self.hub_store.read_chat_approvals)
            self._read_limits()

    # Writes that wait for the user

    def decide_chat(self, request: WriteRequest, approve: bool) -> None:
        self.chat_approvals = tuple(item for item in self.chat_approvals if item.id != request.id)
        self._show_chat(notice="")

        def decide() -> str:
            self.hub_store.decide_chat_write(request.id, approve)
            return request.tool if approve else ""

        self._chat_job("decided", self.chat.id, decide)

    def _chat_decided(self, approved: str) -> None:
        """Once nothing waits any more, tell the agent what was approved, so it repeats those calls."""
        if approved:
            self.chat_approved.append(approved)
        if not self.chat_approvals and self.chat_approved:
            self.ask_chat(self.t("desktop.chat.approved", tools=", ".join(self.chat_approved)), new_question=False)

    # History

    def new_chat(self) -> None:
        self.open_conversation(Conversation(self.chat_view.agent, self.chat_view.model, self.chat_view.effort))

    def open_conversation(self, conversation: Conversation) -> None:
        if self.chat_process is not None or conversation.id == self.chat.id:  # picked again, it keeps its waiting writes
            return
        self.chat_approvals, self.chat_approved = (), []  # the next question ends them in the Hub too
        self.chat = conversation
        self._show_chat(agent=conversation.agent, model=conversation.model, effort=conversation.effort, notice="",
                        begun=bool(conversation.messages), used=conversation.used)
        self._use_agent()
        self.chat_page.composer.question.setFocus()

    def open_chat_by_id(self, chat_id: str) -> None:
        self.open_conversation(next(item for item in self.chat_history if item.id == chat_id))

    def _save_chat(self) -> None:
        """A few milliseconds, so it stays on the Qt thread, where nothing else changes the messages."""
        self.chat.updated = self.now().timestamp()
        others = [item for item in self.chat_history or [] if item.id != self.chat.id]
        self.chat_history = [self.chat, *others]
        try:
            self.chat_service.store.save(self.chat)
        except OSError:
            self.chat_view = replace(self.chat_view, notice="desktop.chat.error.save")

    def delete_chat(self) -> None:
        self._delete(lambda: self.chat_service.store.delete(self.chat.id), keep=lambda item: item.id != self.chat.id)

    def clear_chats(self) -> None:
        self._delete(self.chat_service.store.clear, keep=lambda _item: False)

    def _delete(self, delete: Callable[[], None], keep: Callable[[Conversation], bool]) -> None:
        try:
            delete()
        except OSError:
            self._show_chat(notice="desktop.chat.error.delete")
            return
        self.chat_history = [item for item in self.chat_history or [] if keep(item)]
        self.new_chat()

    def close_chat(self) -> None:
        """The app closes: end the agent's program and keep what it said so far."""
        if self.chat_process is not None:
            self.chat_process.stop()
            self._save_chat()

    # Results and rendering

    def _chat_result(self, kind: str, value: Any) -> None:
        name = kind.removeprefix("chat_")
        if name == "event":
            self._chat_event(value)
        elif name == "done":
            self._chat_done(value)
        elif name == "failed":
            self._chat_failed(*value)
        elif name == "agents":
            self._agents_found(value[1])
        elif name == "history":
            known = {item.id for item in self.chat_history or []}  # a chat may have ended while the files were read
            self.chat_history = [*(self.chat_history or []), *(item for item in value[1] if item.id not in known)]
        elif name == "models":
            self.chat_models[value[0]] = value[1]
            if value[0] == self.chat_view.agent:
                self._use_agent()
                self._read_limits()
        elif name == "limits":
            agent, (model, limits) = value
            self.chat_limits[agent] = limits
            if (agent, model) == (self.chat_view.agent, self.chat_view.model):
                self._show_chat(limits=limits)
        elif value[0] == self.chat.id and self.chat_process is None:  # else the user has moved on
            if name == "approvals":
                self.chat_approvals = value[1]
                self.render()
            else:
                self._chat_decided(value[1])

    def _chat_failed(self, subject: str, name: str) -> None:
        if name in ("history", "limits") or subject not in ("", self.chat.id, self.chat_view.agent):
            return
        self._show_chat(notice=f"desktop.chat.error.{name}")
        if name == "decided" and self.chat_process is None:
            self._chat_decided("")  # the ones approved before it still count

    def _agents_found(self, agents: tuple[ChatAgent, ...]) -> None:
        self._show_chat(agents=agents)
        if self._chat_agent() is None and agents and not self.chat.messages:
            self._show_chat(agent=agents[0].key)
        if self.chat_view.models is None:
            self._show_chat(notice="")
            self._use_agent()

    def _chat_view_now(self) -> ChatView:
        return replace(self.chat_view, hub_running=self._hub_running(), approval=next(iter(self.chat_approvals), None))

    def _render_chat(self, _hub: str | None) -> None:
        self.chat_page.sync(self._chat_view_now())

    def _chat_list(self) -> tuple[tuple[tuple[str, str], ...], str, bool]:
        """The earlier chats, the one that is open, and whether another may be opened."""
        return tuple((item.id, item.title) for item in self.chat_history or ()), self.chat.id, not self.chat_view.busy

    def _render_chat_list(self, _hub: str | None) -> None:
        self.nav.chats.show_chats(*self._chat_list())

    def _render_messages(self, _hub: str | None) -> None:
        self.chat_page.show_messages(self.chat.messages)

    def _chat_prefs(self) -> dict[str, str] | None:
        view = self.chat_view
        return None if not view.agent else {"agent": view.agent, "model": view.model, "effort": view.effort, "mode": "auto" if view.auto else "plan"}
