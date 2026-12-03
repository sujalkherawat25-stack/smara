"""A report tool that was not sure asks the owner (which column is the invoice number? is the file right despite the doubt?). The
model passes the answer back as columns= / owner_confirmed= / every_vendor_has_pan=. Those must come from the owner, not from the
model's own guess.

Seen live: Smara asked "Is the invoice number the first column? Reply yes, or tell me the right column". Two seconds later the
owner's own request arrived ("Check this sales register for gst mistake"; it had crossed with the question), and the model took
that as a yes and passed column A. It was the right column, but nobody had said so.

unanswered() lets such a call through only when an owner message since the question answers it: a yes or a no, a column letter,
a column's name or one of its examples, or a position ('the first one'). Otherwise the tool's question goes back to the model to
ask again. A call that passes answers when the tool never asked (the owner named the columns up front) is left alone."""
import json
import re

ANSWER_KEYS = ("columns", "books_columns", "gstr2b_columns", "book_columns", "bank_columns", "owner_confirmed", "every_vendor_has_pan")

_YES_NO = re.compile(r"\b(?:y+e+s+|yeah|yep|yup|ya|ok(?:ay)?|sure|right|correct|exactly|confirm(?:ed)?|proceed|go ahead|that'?s it|think so|that one|wahi|yahi|"
                     r"no|nope|wrong|haa*n?|hn|ji|jee|sahi|theek|thik|bilkul|nahi|nahin|galat)\b", re.I)
_POSITION = re.compile(r"\b(?:first|second|third|fourth|fifth|last|1st|2nd|3rd|4th|5th|pehl[aie]|pahl[aie]|dusr[aie]|doosr[aie]|"
                       r"teesr[aie]|aakhri|akhri)\b", re.I)
_COLUMN_LETTER = re.compile(r"\bcol(?:umn)?\.?\s*[A-Za-z]{1,2}\b|\b[A-Za-z]{1,2}\s+(?:col(?:umn)?|wala|wali|mein|me)\b|"
                            r"(?:^|[\s,(])(?!I\b)[A-Z]{1,2}(?=[\s,.)!?:]|$)")


def _tool_names(messages: list[dict]) -> dict:
    return {c["id"]: c["function"]["name"] for m in messages for c in (m.get("tool_calls") or []) if c.get("id")}


def _json(text) -> dict:
    try:
        v = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _column_words(question: dict) -> list[str]:
    """Header names and example values the tool showed ('B: Bill No. (e.g. S-101, S-102)')."""
    words = []
    for entry in question.get("columns_in_file") or []:
        s = str(entry)
        head = s.split(":", 1)[1] if ":" in s[:4] else s
        name, _, examples = head.partition("(e.g.")
        name = name.strip()
        if name and name.lower() != "(no name)" and len(name) >= 3:
            words.append(name)
        words += [e.strip(" )") for e in examples.split(",") if len(e.strip(" )")) >= 3]
    for v in (question.get("understood_columns") or {}).values():
        words.append(str(v).split(" (column")[0].strip())
    return [w for w in words if w]


def is_answer(text: str, question: dict) -> bool:
    text = str(text or "")
    if _YES_NO.search(text) or _POSITION.search(text) or _COLUMN_LETTER.search(text):
        return True
    low = " ".join(text.lower().split())
    return any(len(w) >= 3 and w.lower() in low for w in _column_words(question))


def unanswered(messages: list[dict], name: str, args: dict) -> dict | None:
    """The tool's question again when this call passes an answer the owner has not given; None to let the call run."""
    if not isinstance(args, dict) or not any(args.get(k) not in (None, False, "", {}) for k in ANSWER_KEYS):
        return None
    names = _tool_names(messages)
    asked_at, question = -1, {}
    for i, m in enumerate(messages):
        if m["role"] == "tool" and names.get(m.get("tool_call_id")) == name and "question" in (q := _json(m.get("content"))):
            asked_at, question = i, q
    if asked_at < 0:
        return None
    said = [str(m.get("content") or "") for m in messages[asked_at + 1:] if m["role"] == "user"
            and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))]
    if any(is_answer(t, question) for t in said):
        return None
    return {"question": question.get("question"), **{k: question[k] for k in ("columns_in_file", "understood_columns", "read")
                                                     if k in question},
            "not_answered": ("The owner has not answered this yet" + (f": their message since the question was {said[-1][:160]!r}, "
                             "which does not say" if said else "") + ". Do not pass columns, owner_confirmed or every_vendor_has_pan "
                             "for them. Ask the question again in one short message (it may have crossed with theirs) and wait.")}
