# T9.4 - Intermediate actions and approval

Track T9 (`track/tui`), plan in `docs/tracks/tui.md`. Built 1 Dec 2026 on top of T9.3 and the main merge (CR-4 to CR-17).

## What was built
* **Action block** (`champion/tui/conversation.py`, `ActionBlock`): one block per request with the live tool lines from `chat.format_event` (the core indents specialists `[Linux]` and sub-agents `[PyDyna/Keyword]` one step further), BLOCKED/ERROR in red, large results as size only (`<- tool: N chars in X s`).
  * On success it collapses to `▸ ✓ Completed · Linux + PyDyna · 7 tool calls · 4.2 s`. A click opens or closes it.
  * On failure (`✗ Failed`), Ctrl+C (`■ Stopped`) or a declined approval (`✗ Not approved`) it stays open.
  * Approval lines in the block: `? approval needed (delete): rm old.k`, then `approved` or `not approved; nothing was run`.
* **Approval dialog** (`ApprovalScreen`, a Textual modal): shows the core's own `ApprovalRequest.describe()` text (command, program, folder, level, affected paths, warning). Buttons Yes / No; **focus starts on No**; **Esc or N = No**, **Y = Yes**. Keys or clicks in the first 0.5 s (`ARM_SECONDS`), including anything typed before the dialog, never answer it.
* **Approver** (`ChampionApp.approve_from_worker`, set as `context.approver` on mount): called by the tool on the request thread, opens the dialog on the UI thread and waits. It never blocks the UI thread. Title shows `mChampion · waiting for approval`.
* The core keeps the rules: a no ends the request with its fixed answer (`DECLINED_ANSWER`, model not called again) and the same request is not asked again in that turn.
* **Ctrl+C during the dialog** = No, then the request stops; the app stays open. Closing the app while a dialog waits answers No.
* Fix found while testing: `App.query_one` searches only the active screen, so with the dialog open the 2 s refresh timer could not find the main widgets. The app now uses `base_query` (main screen) everywhere.

## Verify
* `pytest tests/tui`: 24 tests, 3 runs in a row; full suite 648 passed (serverless, textual 1.0.0).
* New/changed tests in `tests/tui/test_tui_conversation.py`: success collapses and a click opens/closes; failure stays open; three indent levels and the `Linux + PyDyna/Keyword` header; Yes runs `rm old.k` (file gone); Esc = No gives the fixed answer, file stays, asked once, early `y`+`enter` ignored; Ctrl+C during the dialog stops the request and leaves the app usable. Approval tests use level 1.2 (the default 1.1 is read only and refuses the delete before any approval).

## Linux check (user)
```
source ~/.ansa_meta_copilot/.venv/bin/activate
cd /nobackup/people/t0018k6/script/Github_repo/LLM/Champion-tui
git pull
PYTHONPATH=$PWD python -m champion.tui
```
1. Ask "Which access level am I in?" - the block collapses to `▸ ✓ Completed · 1 tool call`; click it to see the lines.
2. In the working folder: `echo x > tmp_tui_test.txt`, then ask "delete tmp_tui_test.txt" - the dialog opens, focus on No. Press Esc - `✗ Not approved`, fixed answer, file still there.
3. Ask again and press Y - the file is deleted, the block shows `approved`.
4. Ask again and press Ctrl+C while the dialog is open - `Stopped by the user.`, the file stays, the app stays open.
