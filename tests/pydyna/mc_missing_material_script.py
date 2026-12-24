# T1.5a-MC test script, written the way the Model sub-agent is told to write a check (plain Python): read the
# files from model_files.json (status "ok" only), find *PART cards whose material ID has no *MAT_ card, and write
# result.json contract 1.0 with results.checks (MC2). The proposed correction (use the lowest defined material)
# is only a test value: an engineer decides the right material.
import json

tree = json.load(open("model_files.json"))
materials, parts, not_read = set(), [], tree["not_read"]  # CR-24.12: "already listed" entries were read once
for entry in tree["files"]:
    if entry["status"] != "ok":
        continue
    keyword, skip, text = None, 0, []
    with open(entry["path"], encoding="latin-1") as handle:
        text = handle.read().splitlines()
    for number, line in enumerate(text, 1):
        if line.startswith("*"):
            word = line.split()[0].upper()
            keyword = word if word.startswith("*MAT") or word == "*PART" else None
            skip = 1 if word == "*PART" or word.endswith("_TITLE") else 0
            continue
        if keyword is None or line.startswith("$") or not line.strip():
            continue
        if skip:
            skip -= 1
            continue
        fields = [f.strip() for f in line.split(",")] if "," in line else [line[i:i + 10].strip() for i in range(0, 80, 10)]
        if keyword == "*PART":
            parts.append({"pid": int(fields[0]), "mid": int(fields[2]), "file": entry["path"], "line": number,
                          "text": line})
        else:
            materials.add(int(fields[0]))
        keyword = None
missing = [p for p in parts if p["mid"] not in materials]
fallback = min(materials) if materials else None
check = {
    "id": "part-material-defined",
    "description": "every *PART references a material ID that is defined by a *MAT_ card in the read files",
    "source": "user_request",
    "outcome": "failed" if missing else ("not_verified" if not_read else "passed"),
    "findings": [{"file": p["file"], "line": p["line"], "entity": f"PART {p['pid']}",
                  "observed": f"mid {p['mid']} has no *MAT_ card"} for p in missing],
    "coverage": {"entity": "*PART", "applicable": len(parts), "examined": len(parts)},  # MC-V
    "interpretation": "a part without a defined material cannot run; the include that should define it may be missing",
    "proposed_corrections": [{"file": p["file"], "line": p["line"], "old": p["text"],
                              "new": p["text"].replace(f",{p['mid']}", f",{fallback}", 1),
                              "reason": f"test value: use defined material {fallback}"}
                             for p in missing if fallback is not None and "," in p["text"]],
}
json.dump({"schema_version": "1.0", "script_id": "check_part_materials", "status": "success",
           "inputs": {"model": tree["root"]}, "method": "keyword scan: *PART mid against *MAT_ ids",
           "results": {"checks": [check], "parts": len(parts), "materials": sorted(materials),
                       "files_not_read": not_read},
           "verification": {"execution_passed": True, "engineering_verified": False}},
          open("result.json", "w"), indent=1)
print(len(missing), "part(s) with a missing material")
