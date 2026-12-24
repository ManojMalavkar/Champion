# Champion T1.5a-MC-V reviewed check script (22 Dec 2026): every *PART references a material ID (MID) that a
# *MAT_ card in the read model files defines. READ-ONLY: it reads only the files Champion lists in
# model_files.json (status "ok") and writes only result.json in its run folder. Plain Python, standard library.
#
# Reviewed rules (keyword manual, *PART and *MAT_):
# * "*" in column 1 starts a keyword, "$" a comment line; cards are comma separated or 10 characters wide.
# * *PART (exactly; *PART_INERTIA, *PART_COMPOSITE, ... are not handled and are counted under "other_part_keywords"):
#   each part is a heading line and card 1 (PID, SECID, MID, ...); a *PART block may hold several parts.
# * *MAT_<name> and *MAT_<name>_TITLE: card 1 field 1 is the MID (after the title line for _TITLE).
#   *MAT_ADD_*, *MAT_THERMAL_* and *MAT_NONLOCAL refer to or add to a material, or are thermal (TMID): they do
#   not define a structural MID and are not counted as definitions.
# * long format (*KEYWORD with LONG=, or a keyword ending in "+" or "%"), or a MID that is not a whole number
#   (e.g. a &parameter), cannot be decided here: those parts are not examined (coverage shows it; outcome
#   not_verified unless a missing MID is found among the examined parts).
# The proposed correction is a TEST VALUE ONLY (the lowest defined MID): an engineer chooses the real material.
import json

NOT_DEFINITIONS = ("*MAT_ADD_", "*MAT_THERMAL_", "*MAT_NONLOCAL")


def fields(line):
    if "," in line:
        return [f.strip() for f in line.split(",")]
    return [line[i:i + 10].strip() for i in range(0, 80, 10)]


def whole(text):
    try:
        return int(text)
    except ValueError:
        return None


tree = json.load(open("model_files.json"))
parts, materials, other_parts, undecided, long_format = [], {}, 0, [], False
for entry in tree["files"]:
    if entry["status"] != "ok":
        continue
    with open(entry["path"], encoding="latin-1") as handle:
        lines = handle.read().splitlines()
    block, want = None, 0  # block: "part" | "mat"; want: cards still expected in this block
    for number, line in enumerate(lines, 1):
        if line.startswith("*"):
            word = line[1:].split()[0].split(",")[0].upper() if line[1:].split() else ""
            word = "*" + word
            if word == "*KEYWORD" and "LONG" in line.upper():
                long_format = True
            if word.endswith("+") or word.endswith("%"):
                long_format = True
            block, want = None, 0
            if word == "*PART":
                block, want = "part", 1  # heading line next, then card 1, repeated
            elif word.startswith("*PART_"):
                other_parts += 1
            elif word.startswith("*MAT_") and not word.startswith(NOT_DEFINITIONS):
                block, want = "mat", (2 if word.endswith("_TITLE") else 1)
                mat_keyword, mat_line = word, number
            continue
        if block is None or line.startswith("$") or not line.strip():
            continue
        if block == "part":
            if want == 1:  # heading line
                want = 2
                continue
            values = fields(line)
            mid = whole(values[2]) if len(values) > 2 else None
            part = {"pid": values[0], "mid": mid, "mid_text": values[2] if len(values) > 2 else "",
                    "file": entry["path"], "line": number, "text": line}
            parts.append(part)
            if mid is None:
                undecided.append(part)
            want = 1  # the next part's heading, if the block continues
        else:
            want -= 1
            if want == 0:  # card 1 of the material
                mid = whole(fields(line)[0])
                if mid is None:
                    undecided.append({"pid": None, "mid_text": fields(line)[0], "file": entry["path"], "line": number})
                else:
                    materials.setdefault(mid, {"keyword": mat_keyword, "file": entry["path"], "line": mat_line})
                block = None

examined = [] if long_format else [p for p in parts if p["mid"] is not None]
missing = [p for p in examined if p["mid"] not in materials]
fallback = min(materials) if materials else None


def corrected(part):
    if "," in part["text"]:
        cells = part["text"].split(",")
        cells[2] = str(fallback)
        return ",".join(cells)
    text = part["text"].ljust(30)
    return text[:20] + str(fallback).rjust(10) + text[30:]


not_read = tree["not_read"]
if missing:
    outcome = "failed"
elif not parts:
    outcome = "not_applicable"
elif not_read or undecided or long_format or len(examined) < len(parts):
    outcome = "not_verified"
else:
    outcome = "passed"
check = {
    "id": "part-material-defined",
    "description": "every *PART references a material ID defined by a *MAT_ card in the read model files",
    "source": "user_request",
    "outcome": outcome,
    "coverage": {"entity": "*PART", "applicable": len(parts), "examined": len(examined)},
    "findings": [{"file": p["file"], "line": p["line"], "entity": f"PART {p['pid']}",
                  "observed": f"MID {p['mid']} is not defined by any *MAT_ card in the read files"} for p in missing],
    "interpretation": "a part whose material is not defined cannot run; the material may be in a file that was "
                      "not read, or the MID may be a typing error",
    "proposed_corrections": [{"file": p["file"], "line": p["line"], "old": p["text"], "new": corrected(p),
                              "reason": f"TEST VALUE ONLY: use the defined MID {fallback}; an engineer must choose "
                                        "the right material"}
                             for p in missing if fallback is not None and corrected(p) != p["text"]],
}
json.dump({"schema_version": "1.0", "script_id": "model_check_part_material_reviewed", "status": "success",
           "inputs": {"model": tree["root"]},
           "method": "keyword scan: *PART card 1 MID against *MAT_ card 1 MIDs (reviewed script)",
           "results": {"checks": [check], "parts": len(parts), "parts_examined": len(examined),
                       "materials_defined": sorted(materials)[:500], "materials_defined_count": len(materials),
                       "other_part_keywords": other_parts, "long_format": long_format,
                       "undecided": [{k: u[k] for k in ("file", "line", "mid_text")} for u in undecided][:100],
                       "files_not_read": not_read},
           "verification": {"execution_passed": True, "engineering_verified": False}},
          open("result.json", "w"), indent=1)
print(f"{len(parts)} part(s), {len(examined)} examined, {len(materials)} material(s), {len(missing)} missing MID(s)")
