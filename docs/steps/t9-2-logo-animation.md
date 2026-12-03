# T9.2 - Logo animation

Track T9 (`track/tui`), plan in `docs/tracks/tui.md`. Built 1 Dec 2026 after T9.4.

> Removed 3 Dec 2026 at the user's request: the M is on the welcome card, which scrolls away, so it is now a still logo. `gif_frames`, the timer, `--reduced-motion` and `CHAMPION_TUI_REDUCED_MOTION` are gone; `m_logo.gif` is kept but not used. This page is history.

## What was built (`champion/tui/logo.py`)
* Idle: the still PNG (no timer runs, the header does not redraw).
* Thinking (request running, no tool open): the GIF at half speed. Working (a tool is open): the GIF at its own speed.
* Error: the text M in red (as before).
* `gif_frames()`: the GIF's empty frames (frame 0 and the last) are skipped: 61 of 63 frames are shown. All frames are cropped with one box (the union of the frames' boxes), so the M does not jump. Each frame keeps its own time from the GIF.
* Frame time: at least 0.08 s (about 12 redraws a second of the 12x5 logo, fine over SSH), then x2 for Thinking. The floor is applied first: with the floor last, the GIF's 40 ms frames made Thinking and Working both 0.08 s (found by a test).
* Reduced motion: `--reduced-motion` or `CHAMPION_TUI_REDUCED_MOTION=1` shows the still logo in every state; the title still says `thinking` / `working`. The Settings tab (T9.12) will offer it later.
* No Pillow or no logo files: the text M, whose gradient moves while busy (0.45 s steps Thinking, 0.15 s Working).

## Verify
* `pytest tests/tui`: 30 tests, 3 runs in a row; full suite 654 passed (serverless).
* New tests: GIF gives 61 frames of 12x5 cells, first shown frame not empty; env flag; the logo animates only while busy and returns to the still PNG after Ctrl+C with the timer stopped; Working frame time shorter than Thinking; reduced motion keeps the still PNG while thinking; text M pulses without image files.

## Linux check (user)
```
source ~/.ansa_meta_copilot/.venv/bin/activate
cd /nobackup/people/t0018k6/script/Github_repo/LLM/Champion-tui
git pull
PYTHONPATH=$PWD python -m champion.tui
```
1. Ask something: the M plays slowly while the model thinks and faster while a tool runs; it stops on the still logo when the answer comes.
2. Quit (Ctrl+Q) and start again with `--reduced-motion`: the M stays still; the title still shows the state.
