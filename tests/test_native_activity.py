"""The task board's live line: what a job is doing now, in the owner's words, made by code from the step that started."""
from smara.native_activity import step_line


def mcp(tool, **arguments):
    return {"type": "mcpToolCall", "tool": tool, "arguments": arguments}


def test_each_step_says_what_it_acts_on():
    assert step_line(mcp("browser_navigate", url="https://services.gst.gov.in/services/login?token=abc123")) == "Opening services.gst.gov.in/services/login"
    assert step_line(mcp("read_document", path="D:\\Bills\\inv-203.pdf")) == "Reading inv-203.pdf"
    assert step_line(mcp("excel_save", path="C:\\Work\\GST\\GSTR-1 Oct.xlsx")) == "Saving GSTR-1 Oct.xlsx"
    assert step_line(mcp("team_delegate", employee="Isha", task="long text")) == "Handing a job to Isha"
    assert step_line(mcp("browser_steps", steps=[{"click": "a"}, {"click": "b"}, {"type": "c"}])) == "Doing 3 steps in the browser"
    assert step_line(mcp("skill_read", name="Monthly GST summary")) == "Following the skill “Monthly GST summary”"
    assert step_line({"type": "fileChange", "changes": [{"path": "C:\\p\\a.csv"}, {"path": "C:\\p\\b.csv"}]}) == "Saving a.csv, b.csv"
    assert step_line({"type": "webSearch", "query": "GSTR-1 due date January 2027"}) == "Searching the web for “GSTR-1 due date January 2027”"


def test_no_address_query_password_or_typed_secret_reaches_the_line():
    assert "token" not in step_line(mcp("browser_navigate", url="https://bank.example/x?token=s3cr3t"))
    assert step_line(mcp("browser_type", element="Password", text="hunter2")) == "Typing in “Password”"
    assert "hunter2" not in step_line(mcp("browser_type", element="Password", text="hunter2"))
    assert step_line({"type": "commandExecution", "command": "set API_KEY=abc && run.exe"}) == "Running a command"


def test_a_step_without_a_named_target_still_reads_plainly():
    assert step_line(mcp("browser_click")) == "Clicking"
    assert step_line(mcp("some_new_tool", path="D:\\x\\y.txt")) == "Some new tool: y.txt"
    assert step_line({"type": "reasoning"}) == "Thinking it through"
    assert step_line({"type": "userMessage"}) == ""
    assert step_line(mcp("read_document", path="D:\\a.pdf"), started=False) == "Thinking about the next step"


def test_business_book_and_export_desk_steps_read_as_the_owner_says_them():
    """Isha's, Yash's and Anya's jobs read "Books report" and "Export gstr1" on the board (1 Jan 2027 audit)."""
    assert step_line(mcp("books_report", report="gstr1", month="2026-12")) == "Making the GSTR-1 report"
    assert step_line(mcp("books_report", report="sales_register")) == "Making the sales register report"
    assert step_line(mcp("books_order", kind="purchase_order", party="Test Supplier")) == "Drafting the purchase order"
    assert step_line(mcp("books_bill", bill_no="GTP/26-27/8841", party="Test Supplier")) == "Recording supplier bill GTP/26-27/8841"
    assert step_line(mcp("books_reorder")) == "Drafting reorder purchase orders"
    assert step_line(mcp("export_gstr1", month="2026-12")) == "Making the GSTR-1 file for 2026-12"
    assert step_line(mcp("export_invoice", client="Test Client LLC", currency="USD", amount=1200)) == "Making an export invoice for Test Client LLC"
    # Nothing to name: the word that only leads to it goes too.
    assert step_line(mcp("export_invoice")) == "Making an export invoice"
    assert step_line(mcp("team_delegate")) == "Handing a job"
    assert step_line(mcp("books_order")) == "Drafting"
