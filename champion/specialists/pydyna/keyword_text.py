"""CR-24.12 (AM5 round 3, C7): Champion's keyword-text helper for model scripts (standard library only).

Champion copies this file into every run folder of run_model_script as ``champion_keywords.py``; a script uses
``from champion_keywords import keyword_blocks, field``. Rules (LS-DYNA keyword format):
* a line starting with ``*`` starts a keyword; ``$`` starts a comment line; data cards are the other lines;
* the keyword is kept EXACTLY as written (options such as ``_TITLE`` included); ``base`` is the name without a
  trailing ``_TITLE`` (only for grouping - never report ``base`` instead of ``keyword``);
* with the ``_TITLE`` option the first data card is the title (``title``), not a data card;
* fields come from the ORIGINAL, untrimmed line: comma-separated when the line has a comma, else fixed width
  (10 characters by default; columns move if the line is stripped first - round 3 lost two runs to that).
"""

from __future__ import annotations

TITLE_OPTION = "_TITLE"


def field(raw_line: str, index: int, width: int = 10) -> str:
    """Field ``index`` (0 = first) of one data card, from the line as read (only the line end removed)."""
    line = raw_line.rstrip("\r\n")
    if "," in line:
        parts = line.split(",")
        return parts[index].strip() if index < len(parts) else ""
    return line[index * width:(index + 1) * width].strip()


def keyword_name(line: str) -> str:
    """The keyword of a ``*`` line exactly as written, without the ``*`` (e.g. MAT_ELASTIC_TITLE)."""
    words = line[1:].split()
    return words[0].split(",")[0] if words else ""


def base_keyword(keyword: str) -> str:
    upper = keyword.upper()
    return keyword[:-len(TITLE_OPTION)] if upper.endswith(TITLE_OPTION) and len(upper) > len(TITLE_OPTION) else keyword


def keyword_blocks(path: str):
    """Yield one dict per keyword of ``path``, reading line by line (large decks are fine):
    {"keyword": exact name, "base": name without _TITLE, "title": title card text or None, "line": line number of
    the keyword line (1 = first line), "cards": [(line number, raw line without its line end), ...]}."""
    block = None
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for number, raw in enumerate(handle, start=1):
            line = raw.rstrip("\r\n")
            if line.startswith("*"):
                if block is not None:
                    yield _finish(block)
                name = keyword_name(line)
                block = {"keyword": name, "base": base_keyword(name), "title": None, "line": number, "cards": [],
                         "_title_pending": name.upper().endswith(TITLE_OPTION)}
                continue
            if block is None or line.startswith("$") or not line.strip():
                continue
            if block.pop("_title_pending", False):
                block["title"] = line.strip()
                continue
            block["cards"].append((number, line))
    if block is not None:
        yield _finish(block)


def _finish(block: dict) -> dict:
    block.pop("_title_pending", None)
    return block
