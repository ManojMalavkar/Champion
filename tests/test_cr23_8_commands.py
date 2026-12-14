"""CR-23.8: slash commands a specialist registers (/accept, /library), in the chat and the TUI; never model tools."""

from champion.specialists.base import SpecialistCommand, SpecialistSpec
from champion.specialists.commands import run_command, specialist_commands
from test_chat import drive, make_runtime

CALLS = []


def accept(context, argument):
    CALLS.append(argument)
    if argument == "bad":
        return "Not accepted: no such script"
    if argument == "boom":
        raise RuntimeError("disk full")
    return f"Accepted {argument}"


ACCEPT = SpecialistCommand("/accept", "/accept <script_id> <sha8>", "accept a script version", accept)
MEMBER = SpecialistSpec(name="m", title="G/M", description="d", instructions="i",
                        commands=(SpecialistCommand("/library", "/library", "list", lambda c, a: "Library: empty"),))
GROUP = SpecialistSpec(name="g", title="G", description="d", instructions="i", commands=(ACCEPT,), members=(MEMBER,))


def test_chat_runs_a_registered_command_and_audits_it(tmp_path):
    runtime = make_runtime(tmp_path, [])
    runtime.specialists = [GROUP]
    out = drive(runtime, ["/help", "/accept x 1234abcd", "/library", "/accept bad", "/accept boom", "/exit"])
    assert "/accept <script_id> <sha8>" in out and "accept a script version" in out  # in /help
    assert "Accepted x 1234abcd" in out and "Library: empty" in out
    assert "Not accepted: no such script" in out
    assert "/accept failed: RuntimeError: disk full" in out and "Bye." in out
    rows = [r for r in runtime.context.audit.recent(20) if r["tool"] in ("/accept", "/library")]
    assert [(r["agent"], r["decision"]) for r in rows] == [("user", "allow"), ("user", "allow"),
                                                           ("user", "block"), ("user", "error")]
    assert runtime.total_usage.requests == 0  # nothing went to the model


def test_without_the_specialist_the_command_is_unknown(tmp_path):
    runtime = make_runtime(tmp_path, [])
    runtime.specialists = []
    out = drive(runtime, ["/accept x 1234abcd", "/exit"])
    assert "Unknown command /accept" in out


def test_commands_are_not_model_tools():
    from champion.agents.orchestrator import build_orchestrator  # noqa: F401 - the commands are no FunctionTool
    assert set(specialist_commands([GROUP])) == {"/accept", "/library"}
    assert all(not hasattr(c, "on_invoke_tool") for c in specialist_commands([GROUP]).values())


def test_tui_lists_and_runs_registered_commands():
    from champion.tui.commands import specialist_slash_commands

    class Runtime:
        specialists = [GROUP]
        class context:
            audit = None
            level = None

    class App:
        runtime = Runtime()
        notes = []
        def specialist_note(self, text):
            self.notes.append(text)

    found = {c.name: c for c in specialist_slash_commands(Runtime())}
    assert set(found) == {"/accept", "/library"}
    app = App()
    found["/accept"].handler(app, "y 0000ffff")
    assert app.notes == ["Accepted y 0000ffff"]
