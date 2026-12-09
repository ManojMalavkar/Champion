# T1.5a-M0 test script, written the way the Model sub-agent is told to write one (plain Python): read the files
# from model_files.json, use only status "ok" files, write result.json (contract 1.0).
import json

tree = json.load(open("model_files.json"))
materials, problems = [], []
for entry in tree["files"]:
    if entry["status"] != "ok":
        problems.append({"file": entry["path"], "status": entry["status"]})
        continue
    keyword, title, card = None, False, None
    with open(entry["path"], encoding="latin-1") as handle:
        for number, line in enumerate(handle, 1):
            if line.startswith("*"):
                word = line.split()[0].upper()
                keyword = word if word.startswith("*MAT") else None
                title, card = word.endswith("_TITLE"), number
                continue
            if keyword is None or line.startswith("$") or not line.strip():
                continue
            if title:
                title = False
                continue
            first = line.split(",")[0] if "," in line else line[:10]
            materials.append({"id": int(first.strip()), "keyword": keyword, "file": entry["path"], "line": card})
            keyword = None
json.dump({"schema_version": "1.0", "script_id": "extract_materials", "status": "success",
           "inputs": {"model": tree["root"]}, "method": "keyword scan of every readable model file",
           "results": {"materials": materials, "files_not_read": problems},
           "verification": {"execution_passed": True, "engineering_verified": False}},
          open("result.json", "w"), indent=1)
print(len(materials), "materials")
