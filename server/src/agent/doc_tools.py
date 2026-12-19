"""edit_document: change a PDF or Word file the owner sent, in place, instead of making a new one from its text.

The engine (doc_engine.py) runs inside the sandbox; its source travels with each job. A PDF keeps its logos, frame, fonts and
layout; a Word file keeps its formatting. The saved copy is read back and checked before it is offered for sending.
"""
import json
import re
from pathlib import Path

from src.agent import actions
from src.box.sandbox import safe_name

ENGINE = Path(__file__).with_name("doc_engine.py").read_bytes()
EXT = (".pdf", ".docx")
CODE = "import sys\nsys.path.insert(0, 'in')\nimport _doc_engine as de\nRESULT = de.main('in/_spec.json')\n"


def _out_name(name: str, wanted) -> str:
    stem, ext = (name.rsplit(".", 1) + [""])[:2]
    if isinstance(wanted, str) and wanted.strip():
        base = re.sub(r"\.(pdf|docx)$", "", wanted.strip(), flags=re.I)
        return safe_name(base) + "." + ext.lower()
    return safe_name(stem + "_edited") + "." + ext.lower()


async def edit_document(app, ctx, args: dict) -> dict:
    ref = str(args.get("file_ref") or "")
    reps = args.get("replacements") or []
    fields = args.get("fields") or {}
    keep = args.get("keep_pages")
    if isinstance(reps, dict):
        reps = [reps]
    if not isinstance(reps, list) or not all(isinstance(r, dict) for r in reps) or not isinstance(fields, dict):
        return {"error": "replacements must be a list like [{\"find\": \"Student1 Name\", \"replace\": \"Meera Shah\"}]; fields an object {name: value}"}
    if not reps and not fields and keep is None:
        return {"error": "nothing to change: give replacements, fields or keep_pages"}
    data, _, filename = await actions._fetch(app, ref, ctx)
    name = safe_name(filename or "file.pdf")
    if not name.lower().endswith(EXT):
        return {"error": f"{filename!r} is not a PDF or Word (.docx) file. A photo or screenshot cannot be edited: ask the owner for the original file."}
    out_name = _out_name(name, args.get("output_name"))
    spec = {"src": f"in/{name}", "dst": f"out/{out_name}", "replacements": reps[:60], "fields": fields,
            "keep_pages": keep if isinstance(keep, list) else None, "preview": bool(args.get("preview"))}
    res = await app.state.sandbox.run(CODE, {name: data, "_doc_engine.py": ENGINE,
                                             "_spec.json": json.dumps(spec, ensure_ascii=False).encode("utf-8")}, timeout_s=120)
    if res.get("timed_out"):
        return {"error": "the file took too long to edit here", "saved": False}
    out = res.get("result")
    if not isinstance(out, dict):
        return {"error": (res.get("error") or res.get("stderr") or "the file could not be edited")[-500:], "saved": False}
    refs = [f"sandbox:{res['job_id']}:{n}" for n in res.get("outputs") or []] if res.get("job_id") else []
    if out.get("saved") and out.get("verified") and refs:
        out.update({"file_ref": refs[0], "filename": out_name, "_new_files": refs,
                    "next": ("Send it with send_file_to_owner(file_ref). Tell the owner in plain words what was changed and what was left as it was "
                             "(logos, layout, other pages). If 'note' is present, say it. A further change to this file uses THIS file_ref.")})
    elif out.get("saved") and not out.get("verified"):
        out = {**out, "saved": False, "error": "the saved copy did not check out; it was NOT kept. Tell the owner it could not be done safely."}
    return out
