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


# ---- pdf_tool: page work on PDFs and photos they sent (pdf_engine.py, the same file Smara Desktop uses) ---------------------
PDF_ENGINE = Path(__file__).with_name("pdf_engine.py").read_bytes()
PDF_CODE = "import sys\nsys.path.insert(0, 'in')\nimport _pdf_engine as pe\nRESULT = pe.main('in/_spec.json')\n"
PDF_OPS = ("merge", "split", "pages", "stamp", "info")
_OPTIONS = {"at", "fit", "ranges", "order", "delete", "rotate", "rotate_pages", "blank_after", "text", "watermark", "page_numbers",
            "position", "on_pages", "width_mm", "x_mm", "y_mm", "size", "color", "opacity", "bold", "margin_mm", "password",
            "number_position", "number_size"}


async def pdf_tool(app, ctx, args: dict) -> dict:
    op = args.get("op")
    refs = args.get("file_refs") or ([args["file_ref"]] if args.get("file_ref") else [])
    refs = [refs] if isinstance(refs, str) else refs
    if op not in PDF_OPS:
        return {"error": f"op must be one of {', '.join(PDF_OPS)}"}
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        return {"error": "file_refs: the file_refs of the PDFs or photos, in the order wanted"}
    opts = args.get("options") or {}
    opts = opts if isinstance(opts, dict) else {}
    opts = {**{k: v for k, v in args.items() if k in _OPTIONS}, **opts}      # options written at the top level are read too
    unknown = sorted(set(opts) - _OPTIONS)
    files, names = {}, []
    for ref in refs[:20] + ([args["picture_ref"]] if op == "stamp" and args.get("picture_ref") else []):
        data, _, filename = await actions._fetch(app, ref, ctx)
        name = safe_name(filename or "file.pdf")
        while name in files or name.startswith("_"):
            name = "x" + name
        files[name] = data
        names.append(name)
    if op == "stamp":                          # one PDF at a time, then the picture (logo, signature) when there is one
        names = names[:1] + (names[-1:] if args.get("picture_ref") and len(names) > 1 else [])
    want = args.get("output_name")
    out_name = (safe_name(re.sub(r"\.pdf$", "", str(want).strip(), flags=re.I)) + ".pdf") if isinstance(want, str) and want.strip() else None
    spec = {"op": op, "inputs": [f"in/{n}" for n in names], "args": {k: v for k, v in opts.items() if k in _OPTIONS}, "out_name": out_name}
    res = await app.state.sandbox.run(PDF_CODE, {**files, "_pdf_engine.py": PDF_ENGINE,
                                                 "_spec.json": json.dumps(spec, ensure_ascii=False).encode("utf-8")}, timeout_s=120)
    if res.get("timed_out"):
        return {"error": "the files took too long here; try fewer pages at once"}
    out = res.get("result")
    if not isinstance(out, dict):
        return {"error": (res.get("error") or res.get("stderr") or "the PDF could not be made")[-500:]}
    if unknown:
        out["ignored_options"] = unknown
    if out.get("error") or op == "info":
        return out
    made = [m["name"] for m in out.get("made") or []]
    refs_out = [f"sandbox:{res['job_id']}:{n}" for n in made if n in (res.get("outputs") or [])]
    if not out.get("verified") or len(refs_out) != len(made):
        return {"error": "the new file did not check out, so it was not kept"}
    out.update({"file_refs": refs_out, "file_ref": refs_out[0], "output_file_refs": refs_out, "_new_files": refs_out,
                "next": "Send with send_file_to_owner (each file_ref). Say in one line what changed; their original file is unchanged. "
                        "A further change uses THIS file_ref."})
    return out
