"""Plain command-line chat (steps 1-2a). The Textual TUI follows in fast demo step 6.

``read_line`` and ``write`` are parameters so tests can drive the chat without
a terminal. One event loop runs the whole chat, because the OpenAI client must
stay on the loop it was first used on.

Answers are Markdown (the model writes it; the TUI will render the same text).
In a terminal the final answer is rendered with ``rich`` (bold, lists, code,
tables); when output goes to a file or pipe, or with ``--plain``, it is printed
as raw text. Tool lines and BLOCKED/ERROR reasons always stay plain.

Step 4a: after a turn that changed files the chat prints one line
(``Changed files this turn: N (see /changes)``); ``/changes`` lists the
session's changes and ``/undo`` / ``/undo N`` takes them back. Deletes ask
``Approve? [y/N]`` in the chat (default no); in ``champion chat -q`` nobody
can answer, so such commands are refused.

Step 4e: ``/access`` shows and changes the per-folder access list (read or
edit per folder, plus everything else); see ``access_commands.py``.

M6 (CR-2): ``/memory`` shows and changes the memory (``memory/commands.py``);
at start, requests of this working folder that never ended are listed.
"""

from __future__ import annotations

import asyncio
import os
import select
import sys
from typing import Callable, TextIO

from agents.exceptions import MaxTurnsExceeded

from champion.specialists.commands import help_lines, run_command, specialist_commands  # CR-23.8
from champion import __version__
from champion.access_commands import chat_access
from champion.core.config import ACCESS_LEVELS
from champion.core.hooks import ToolEvent
from champion.core.runtime import ChampionRuntime
from champion.memory.commands import memory_command
from champion.policy.levels import BUILT_IN
from champion.policy.scope import PolicyDenied
from champion.tools.changes import changes_text, turn_summary, undo
from champion.tools.guard import ToolError

HELP = """Commands:
  /help          show this help
  /level         show the access level and the levels you can choose
  /level NAME    change the access level (1.1, 1.2, 2.1, 2.2, custom); your folders are kept
  /access        show the per-folder access list (/access help for add, set, remove, save ...)
  /audit         last tool calls of this chat (from the audit log)
  /changes       files changed in this session, newest first
  /undo          undo the last tool call's changes (file tools: edit, create, write, change set, organize)
  /undo N        undo change number N
  /new           start a new conversation (forget history and working memory)
  /memory        memory status (/memory help for preferences, summaries, project ...)
  /usage         tokens used in this chat
  /exit          quit (also /quit or Ctrl-D)"""


def describe_error(exc: Exception) -> str:
    """Short error text. For API errors only type and HTTP status are shown."""
    try:
        import openai

        if isinstance(exc, openai.APIStatusError):
            return f"{type(exc).__name__} (HTTP {exc.status_code}) from the OpenAI API"
        if isinstance(exc, openai.APIConnectionError):
            return "cannot reach the OpenAI API (connection error)"
    except ImportError:
        pass
    return f"{type(exc).__name__}: {exc}"


def format_event(event: ToolEvent, orchestrator: str = "Champion") -> str:
    """One line per tool call; calls made inside a specialist are indented and named, calls of a
    sub-agent (``PyDyna/Keyword``) one step further (step M0)."""
    depth = event.agent.count("/")
    prefix = "  " if event.agent in (orchestrator, "") else f"      {'    ' * depth}[{event.agent}] "
    if event.phase == "start":
        return f"{prefix}-> {event.tool}({event.arguments})"
    for marker in ("BLOCKED", "ERROR", "STOPPED", "Not run"):  # CR-24.13: "Not run" says why, too
        if event.result_preview.startswith(marker + ":"):
            # CR-24.1: whole first line only (AM5 round 1 showed a header cut after "passed on unchanged by")
            first = event.result_preview.split("\n", 1)[0][:300]
            rest = event.result_chars - len(first)
            return f"{prefix}<- {event.tool}: {first}" + (f" [+{rest} more chars]" if rest > 0 else "")
    waited = getattr(event, "approval_seconds", 0.0) or 0.0
    return (f"{prefix}<- {event.tool}: {event.result_chars} chars in {event.seconds:.2f} s"
            + (f" (+ waiting for approval {waited:.1f} s)" if waited >= 0.05 else ""))


def level_command(runtime: ChampionRuntime, argument: str) -> str:
    context = runtime.context
    if not argument:
        lines = [f"Access level {context.level.describe()}", "Levels:"]
        lines += [f"  {level.describe()}" for level in BUILT_IN.values()]
        lines.append("  custom: from policy.custom in config.yaml")
        lines.append("Folders with their own right: /access")
        return "\n".join(lines)
    if argument.lower() not in ACCESS_LEVELS:
        return f"Unknown level {argument}; choose one of {', '.join(ACCESS_LEVELS)}"
    level = context.set_level(argument)
    return f"Access level is now {level.describe()}"


def audit_command(runtime: ChampionRuntime, limit: int = 10) -> str:
    rows = runtime.audit.recent(limit)
    if not rows:
        return "No tool calls in this chat yet."
    return "\n".join(f"  {r['ts'][11:19]} {r['access_level']:>6} {r['decision']:<5} {r['tool']} {r['arguments']}"
                     + (f" - {r['reason']}" if r["reason"] else "") for r in rows)


def use_markdown(plain: bool, stream: TextIO | None = None) -> bool:
    """Render Markdown only for a terminal and only when ``--plain`` is not given."""
    stream = sys.stdout if stream is None else stream
    isatty = getattr(stream, "isatty", None)
    return not plain and callable(isatty) and bool(isatty())


def markdown_printer(console=None) -> Callable[[str], None]:
    """Return a function that prints ``champion>`` and the answer rendered as Markdown."""
    from rich.console import Console
    from rich.markdown import Markdown

    console = console or Console()

    def show(text: str) -> None:
        console.print("champion>", style="bold cyan")
        console.print(Markdown(text))

    return show


AnswerPrinter = Callable[[str], None]


def pending_terminal_input(stream: TextIO | None = None, settle: float = 0.05) -> str:
    """Remove and return input already waiting on the terminal (pasted or typed ahead).

    Local 4d check: a 60-line paste into the chat became 60 messages, and the line after
    "Run the tests" answered the Approve? prompt. Not a terminal: nothing is read."""
    stream = sys.stdin if stream is None else stream
    try:
        if not stream.isatty():
            return ""
        fd = stream.fileno()
    except (AttributeError, ValueError, OSError):
        return ""
    chunks = []
    try:
        while select.select([fd], [], [], settle)[0]:  # the rest of a paste arrives within ms
            data = os.read(fd, 65536)
            if not data:
                break
            chunks.append(data)
        try:
            import termios
            termios.tcflush(fd, termios.TCIFLUSH)  # also a half-typed line without Enter
        except (ImportError, OSError):
            pass
    except (OSError, ValueError):
        pass
    return b"".join(chunks).decode("utf-8", errors="replace")


APPROVAL_YES = ("y", "yes")
APPROVAL_NO = ("n", "no", "")  # empty = the default (N)
APPROVAL_ASKS = 3  # CR-24.1: a malformed answer is asked again, at most this many prompts in all, then no


def make_approver(read_line: Callable[[str], str], write: Callable[[str], None],
                  pending: Callable[[], str] | None = None) -> Callable:
    """y/N prompt for runs, edits, deletes: y/yes approves; n/no or an empty answer is no. CR-24.1 (AM5 round 1,
    9 Dec 2026: "^[[Cy" counted as no): any other answer is asked again, at most APPROVAL_ASKS prompts, then no.
    Input typed or pasted before the prompt is discarded: only an answer typed after it counts."""
    def approve(request) -> bool:
        write(request.describe())
        early = pending() if pending else ""
        if early.strip():
            lines = len(early.strip().splitlines())
            write(f"  (ignored {lines} line(s) typed or pasted before this prompt; "
                  "only an answer typed now counts)")
        approved = False
        for ask in range(APPROVAL_ASKS):
            try:
                reply = read_line("Approve? [y/N] ")
            except (EOFError, KeyboardInterrupt):
                reply = "n"
            answer = reply.strip().lower()
            if answer in APPROVAL_YES + APPROVAL_NO:
                approved = answer in APPROVAL_YES
                break
            if ask < APPROVAL_ASKS - 1:
                write(f"  {reply.strip()!r} is not a valid answer: type y (yes) or n (no), then Enter")
        write("  approved" if approved else "  not approved; nothing was run")
        return approved
    return approve


def undo_command(runtime: ChampionRuntime, argument: str) -> str:
    number = None
    if argument:
        if not argument.lstrip("#").isdigit():
            return "Use /undo or /undo N (N = number from /changes)"
        number = int(argument.lstrip("#"))
    try:
        report = undo(runtime.context, number)
    except (ToolError, PolicyDenied) as exc:
        return f"Undo refused: {exc}"
    note = getattr(runtime, "add_note", None)
    details = [line.strip() for line in report.splitlines()[1:] if line.strip()]
    if callable(note) and report.startswith("Undo:") and details:
        note("the user typed /undo; these changes were taken back on disk: " + "; ".join(details))
    return report


def answer_record_line(turn) -> str:
    """CR-24.11: one line naming the audit record of the answer just shown (or why there is none)."""
    if getattr(turn, "answer_id", None) is not None:
        return f" Answer record: #{turn.answer_id}, SHA-256 {turn.answer_sha256[:16]}"
    note = getattr(turn, "answer_note", "")
    return f" Note: {note}" if note else ""


async def answer(runtime: ChampionRuntime, text: str, write: Callable[[str], None],
                 show_answer: AnswerPrinter | None = None) -> bool:
    """Run one turn and print it. Returns False if the turn failed.

    ``show_answer`` prints the final answer (Markdown renderer); without it the
    answer is written as plain text after ``champion>``.
    """
    audit = runtime.context.audit
    changes_before = audit.change_count() if audit is not None else 0
    memory = getattr(runtime.context, "memory", None)
    problems_before = memory.problem_count if memory is not None else 0
    try:
        turn = await runtime.ask(text, on_tool_event=lambda e: write(format_event(e)))
    except MaxTurnsExceeded:
        write(f"Stopped: the agent used all {runtime.max_turns} turns without a final answer.")
        return False
    except Exception as exc:  # keep the chat alive after API or tool errors
        write(f"Error: {describe_error(exc)}")
        return False
    if getattr(turn, "verbatim", False):  # CR-13.1: plain text, every line break kept (no Markdown)
        write("champion>")
        write(turn.text)
    elif show_answer is not None:
        show_answer(turn.text)
    else:
        write(f"champion> {turn.text}")
    # CR-24.11: on the tokens line, the audit record of the answer just shown (checkable by its SHA-256)
    write(f"  [{turn.usage.total_tokens} tokens, {turn.usage.requests} model call(s)]{answer_record_line(turn)}")
    summary = turn_summary(runtime.context, changes_before)
    if summary:
        write(summary)
    warning = audit.take_warning() if audit is not None and hasattr(audit, "take_warning") else ""
    if warning:  # CR-18: one line, the chat goes on
        write(f"  Note: {warning}")
    if memory is not None and memory.problem_count > problems_before:  # one note per turn
        write(f"  Memory: {memory.problems[-1]} (the answer is not affected; /memory)")
    return True


async def chat_loop(runtime: ChampionRuntime, read_line: Callable[[str], str] = input,
                    write: Callable[[str], None] = print,
                    show_answer: AnswerPrinter | None = None,
                    pending: Callable[[], str] | None = None) -> None:
    if pending is None:
        pending = pending_terminal_input if read_line is input else (lambda: "")
    groups = getattr(runtime.context, "sub_agents", {}) or {}
    specialists = ", ".join(name + (f" ({', '.join(groups[name])})" if groups.get(name) else "")
                            for name in runtime.context.specialists) or "none yet"
    write(f"Champion {__version__} - model {runtime.config.get('llm.model_id')}, "
          f"access level {runtime.context.level.describe()}, specialists: {specialists}. /help for commands.")
    agent_models = getattr(runtime, "agent_models", {}) or {}  # CR-8
    if agent_models:
        write("Agent models: " + ", ".join(f"{name} {model}" for name, model in agent_models.items())
              + "; all other agents: " + str(runtime.config.get("llm.model_id")) + ".")
    program_tools = getattr(runtime, "program_tools", [])
    if program_tools:
        write(f"Programs: {', '.join(program_tools)}.")
    audit = getattr(runtime.context, "audit", None)
    start_warning = audit.take_warning() if audit is not None and hasattr(audit, "take_warning") else ""
    if start_warning:  # CR-18.1: the database was locked when Champion started
        write(f"Note: {start_warning}")
    if not runtime.config.get("llm.verify_tls"):
        write("Note: TLS certificate check is off (llm.verify_tls: false); the model server is not verified.")
    for problem in getattr(runtime, "specialist_problems", []):
        write(f"Warning: {problem}")
    for warning in runtime.context.access_warnings:
        write(f"Warning: {warning}")
    memory = getattr(runtime.context, "memory", None)
    if memory is not None:
        unfinished = memory.unfinished()
        if unfinished:
            write(f"Note: {len(unfinished)} earlier request(s) in this folder never ended "
                  f"({', '.join(s.request_id for s in unfinished[:5])}); /memory unfinished")
    runtime.context.approver = make_approver(read_line, write, pending)

    def confirm(prompt: str) -> bool:
        try:
            return read_line(prompt).strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False
    while True:
        try:
            line = (await asyncio.to_thread(read_line, "you> ")).strip()
        except (EOFError, KeyboardInterrupt):
            write("")
            break
        if not line:
            continue
        extra = pending().strip()
        if extra:  # a paste: one message, and no /commands run from it
            line = f"{line}\n{extra}"
            write(f"  (pasted text: {len(line.splitlines())} lines taken as one message)")
            await answer(runtime, line, write, show_answer)
            continue
        if line in ("/exit", "/quit"):
            break
        command, _, argument = line.partition(" ")
        if line == "/help":
            write(HELP + ("\n" + "\n".join(help_lines(runtime.specialists)) if help_lines(runtime.specialists) else ""))
        elif command == "/level":
            write(level_command(runtime, argument.strip()))
        elif command == "/access":
            write(chat_access(runtime.context, argument, confirm))
        elif line == "/audit":
            write(audit_command(runtime))
        elif line == "/changes":
            write(changes_text(runtime.context))
        elif command == "/undo":
            write(undo_command(runtime, argument.strip()))
        elif command == "/memory":
            write(memory_command(runtime, argument))
        elif line == "/new":
            runtime.new_session()
            write("New conversation started.")
        elif line == "/usage":
            u = runtime.total_usage
            write(f"{u.total_tokens} tokens ({u.input_tokens} in, {u.output_tokens} out), {u.requests} model calls")
        elif command in (registered := specialist_commands(runtime.specialists)):  # CR-23.8
            write(run_command(registered[command], runtime.context, argument))
        elif line.startswith("/"):
            write(f"Unknown command {line}. {HELP}")
        else:
            await answer(runtime, line, write, show_answer)
    write("Bye.")


def run_chat(runtime: ChampionRuntime, question: str | None = None, plain: bool = False) -> int:
    """Entry point used by ``champion chat``; returns the exit code."""
    show_answer = markdown_printer() if use_markdown(plain) else None
    try:
        if question:
            return 0 if asyncio.run(answer(runtime, question, print, show_answer)) else 1
        asyncio.run(chat_loop(runtime, show_answer=show_answer))
        return 0
    except KeyboardInterrupt:
        print("\nBye.")
        return 130
