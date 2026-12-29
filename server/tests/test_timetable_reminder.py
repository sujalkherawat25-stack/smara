"""A student's timetable: read with its columns, readable again when a reminder comes due, and no file made that nobody asked for."""
import pytest

from src.agent import due_run, extras, policy, reader, tools
from src.agent.policy import SessionCtx
from src.agent_loop import owes_file
from evals.regression.scenarios import FILES, TIMETABLE_DAYS

KEPT = "local:abcdefghijklmnop:timetable.pdf"


def _columns(line: str, cells: list[str]) -> list[int]:
    at, found = 0, []
    for cell in cells:
        at = line.index(cell, at)
        found.append(at)
        at += len(cell)
    return found


def test_a_table_keeps_each_value_under_its_day():
    text = reader.pdf_text(FILES["class_timetable.pdf"][1])["text"]
    lines = text.splitlines()
    header = next(line for line in lines if "MON" in line)
    heads = _columns(header, ["MON", "TUE", "WED", "THU", "FRI", "SAT"])
    first = next(line for line in lines if line.startswith("09.00") or "09.00" in line)
    values = [TIMETABLE_DAYS[d][0] for d in ("MON", "TUE", "WED", "THU", "FRI")]
    for head, at in zip(heads, _columns(first, values)):
        assert abs(head - at) <= 3, text
    assert "Sports and club day" in text


def test_ordinary_writing_is_read_as_before():
    from io import BytesIO

    from pypdf import PdfReader
    data = FILES["cover_template.pdf"][1]
    plain = "\n\n".join(p.extract_text() or "" for p in PdfReader(BytesIO(data)).pages)
    assert reader.pdf_text(data)["text"] == plain.strip() or reader.pdf_text(data)["text"] == plain


def test_a_reminder_the_owner_asked_for_can_open_their_kept_file():
    due = SessionCtx("s", "t", "SYSTEM", asked_by_owner=True)
    assert policy.can_open(KEPT, due)
    assert policy.pre_tool_use(due, "read_attachment", {"file_ref": KEPT}, frozenset({"read_attachment"})).verdict == "allow"
    for other in (SessionCtx("s", "t", "SYSTEM"), SessionCtx("s", "t", "UNTRUSTED")):     # Smara's own follow-up, a customer
        assert not policy.can_open(KEPT, other)
    assert not policy.can_open("whatsapp:m1:x.pdf", due)       # someone's upload that is not a kept file


def _due(instruction: str) -> list[dict]:
    return [{"role": "user", "content": due_run.build(instruction, "", "Wednesday 23 December, 11:00")}]


@pytest.mark.parametrize("instruction", [
    "Aaj ka time table bhejo. Timetable PDF (class_tt.pdf) se aaj ke din ke hisaab se subject padho.",
    "5 min baad class hai, subject bhejo (timetable PDF se aaj ke din ke hisaab se).",
    "Send today's classes from the timetable PDF.",
    "Read my excel and send me today's dues.",
])
def test_a_file_a_reminder_only_reads_from_is_not_owed(instruction):
    assert not owes_file(_due(instruction))


@pytest.mark.parametrize("instruction", ["Send me the sales report as a PDF.", "Excel se PDF bana ke bhejo."])
def test_a_file_a_reminder_asks_for_is_owed(instruction):
    assert owes_file(_due(instruction))


@pytest.mark.parametrize("caption, owed", [
    ("Northwind sent this mail. What should I do?", False),          # the attachment's own name is not a file asked for
    ("", False),
    ("Make this into an excel and send it", True),                    # a file asked for in the caption still is
])
def test_a_file_the_owner_attached_is_not_a_file_they_asked_for(caption, owed):
    content = f"{caption}\n[The owner attached a file: file_ref=whatsapp:919000000001:northwind_mail.pdf; caption: {caption or '-'}]".strip()
    assert owes_file([{"role": "user", "content": content}, {"role": "assistant", "content": "Done."}]) is owed


def test_the_saved_words_are_the_persons_not_a_check_of_ours():
    messages = [{"role": "user", "content": "remind me 5 minutes before every class"},
                {"role": "assistant", "content": "All set."},
                {"role": "user", "content": "[system note] Before this goes out: a check found no tool result showing these done."}]
    assert extras._owner_words(messages, None) == "remind me 5 minutes before every class"


def test_the_spaces_that_hold_columns_do_not_cut_a_file_short():
    row = "09.00" + " " * 60 + "MATHS" + " " * 60 + "PHYSICS"
    result = {"text": "\n".join([row] * 80) + "\nLAST LINE"}
    assert len(tools.bounded(result)) < len(result["text"])
    assert "LAST LINE" in tools.bounded(result, 6000 + reader.column_padding(result))
    assert reader.column_padding({"error": "x"}) == 0
