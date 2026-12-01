# T9.3 - Conversation tab

Track T9 (`track/tui`), plan in `docs/tracks/tui.md`. Built after the user's first run of T9.1 ("there is no user input at bottom"), 22 Nov 2026.

## What was built
* `champion/tui/conversation.py`
  * `ChatInput` (TextArea): Enter sends; Shift+Enter or Ctrl+J adds a line (many terminals send Shift+Enter as plain Enter, so Ctrl+J always works); a paste stays one message; Up/Down recall earlier inputs while the box is empty or shows a recalled input.
  * `ConversationView`: your text right-aligned in the accent colour, answers left-aligned as Markdown, no speaker labels. Not focusable, so the focus stays in the input.
  * `ActionBlock`: the live tool lines of one request (`chat.format_event`), BLOCKED/ERROR in red; at the end `✓ Completed · Linux · 3 tool calls · 4.2 s` (or Failed / Stopped). Removed when the request used no tool. Collapsing comes in T9.4.
  * `TeeRuntime`: gives `chat.answer` the runtime, but every tool event also reaches the TUI first (for the logo state and the block).
* `champion/tui/app.py`
  * The request runs in a Textual thread worker with its own event loop and goes through `champion.chat.answer`, so error texts, the max-turns stop, the tokens line `[N tokens, M model call(s)]` and the change summary are the chat's own.
  * One request at a time: the input is disabled while it runs and the hint says `working... Ctrl+C cancels this request`.
  * Ctrl+C cancels the request (the task is cancelled in its loop) and shows `Stopped by the user.`; it never quits the app. Ctrl+Q quits.
  * Logo state: thinking (request running, no tool open), working (a tool runs), idle, error (red M; the request ended with an error). The title shows `mChampion · thinking` etc. The pulse/GIF comes in T9.2.
  * Slash commands (`/access`, `/changes`, ...) are not sent to the model; a note says they come later (T9.5). `/exit` and `/quit` close the TUI. A line like `/CAE/model what is in it?` is a normal question.
* Approvals: the TUI has no approver yet (T9.4), so a command that needs approval is refused by the policy ("not possible here") and nothing runs.

## Fix after the first Linux run (22 Nov 2026)
* Every second request failed with `Error: RuntimeError: Event loop is closed`. Cause: a new event loop per request; the OpenAI client keeps its HTTP connections on the loop of its first request. Fix: one request loop in a background thread for the whole session (`ChampionApp.request_loop`, stopped when the app closes); the Textual thread worker waits for each request. Regression test `test_tui_requests_share_one_loop_no_event_loop_closed` (a fake model bound to its first loop) fails on the old code and passes now. Note: the attribute is `_requests_loop`, because Textual's `App` uses `_loop` itself.
* Shift+Enter: many terminals send it as plain Enter, so the TUI cannot see it. Ctrl+J and Alt+Enter also add a line. Shift+Enter works where the terminal reports it.
* Key test on the user's Linux terminal (1 Dec 2026): Shift+Enter -> `key='enter'` (same as Enter, cannot be told apart); Alt+Enter -> `escape` then `enter`. So the input treats Escape + Enter within 0.15 s as a new line (a typed Esc, then Enter later still sends). Hint now says "Alt+Enter or Ctrl+J new line".
* RAM/Disk lines shortened so they do not wrap in the 30-column right panel.

## Keys changed (user's choice, 1 Dec 2026)
* **Enter adds a new line**; **Ctrl+S sends**, and a **Send** button next to the input sends too. This replaces "Enter sends" above (the Escape+Enter timing is removed). Ctrl+J and Shift+Enter also add a line.
* The Send button is disabled while a request runs and is click-only (not focusable: a focusable widget in the Conversation pane pulled the tabs back to Conversation).
* Tests: `send()` uses Ctrl+S; Enter/Ctrl+J/Shift+Enter add lines and nothing is sent; Ctrl+S on an empty box sends nothing; `test_tui_send_button_sends_and_is_disabled_while_running`. 21 TUI tests (3 runs), full suite 645 passed. Pushed as 97b3008.

## Verify
* `pytest tests/tui` - 19 tests (8 new in `test_tui_conversation.py`): answer left / question right / no labels / tokens line; tool lines and Completed header with thinking -> working -> idle; error note + red logo + next request works; Ctrl+C stops a slow request without quitting; Enter vs Ctrl+J / Shift+Enter; Up/Down history; slash commands not sent; a delete via the Linux agent is BLOCKED and the file stays.
* TUI tests 3 runs in a row: 19 passed each; full suite on serverless: 288 passed.
* After the fix: 20 TUI tests, 3 runs in a row; full suite 289 passed.

## Linux check (user)
```
source ~/.ansa_meta_copilot/.venv/bin/activate
cd /nobackup/people/t0018k6/script/Github_repo/LLM/Champion-tui
git pull
PYTHONPATH=$PWD python -m champion.tui
```
1. Ask "Which access level am I in?" - question right, answer left, a Completed line with 1 tool call.
2. Ask the Linux agent to list files in the working folder - `[Linux]` lines in the block.
3. Paste 10 lines - one message; Ctrl+J adds a line.
4. Ask something long and press Ctrl+C - `Stopped by the user.`, the app stays open.
5. Ask to delete a file - refused (no approval dialog until T9.4), the file stays.
