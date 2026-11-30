"""The summary boxes at the top of a PDF report. In a GST report a crore figure ran past the edge of its box, and the boxes
grouped digits in thousands (306,450.37) while the chat and the tables used lakhs (3,06,450.37)."""
import re
import sys
from pathlib import Path

import pytest

from src.agent import gst

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sandbox"))
import smara_docs  # noqa: E402


def row(*values: str) -> list[dict]:
    return [{"label": "x", "value": v} for v in values]


def sizes(items: list[dict]) -> set[str]:
    html = smara_docs.build_html({"title": "t", "blocks": [{"type": "stats", "items": items}]})
    return set(re.findall(r"class='stat-v' style='color:#[0-9a-f]+(?:;font-size:([\d.]+)pt)?'", html))


def test_the_gst_boxes_group_money_in_lakhs_and_crores():
    res = {"counts": {"books_invoices": 380, "gstr2b_invoices": 375, "matched": 358}, "itc_at_risk_rupees": 306450.37,
           "claimable_itc_rupees": 7527391.93,
           **{k: [] for k in ("in_books_not_in_2b", "amount_mismatch", "in_2b_not_in_books", "double_booked_in_books",
                              "itc_blocked_17_5_to_review", "itc_not_available_per_2b", "possible_matches")}}
    values = {i["label"]: i["value"] for i in gst.report_blocks(res)[0]["items"]}
    assert values["ITC at risk"] == "₹3,06,450.37" and values["Claimable this month"] == "₹75,27,391.93"


def test_short_figures_keep_the_full_size_and_a_long_one_shrinks_the_whole_row():
    assert sizes(row("380", "375", "358", "₹450.00", "₹900.00")) == {""}
    (size,) = sizes(row("380", "375", "358", "₹3,06,450.37", "₹75,27,391.93"))
    assert smara_docs.STAT_MIN_PT <= float(size) < smara_docs.STAT_PT


@pytest.mark.parametrize("value", ["₹75,27,391.93", "₹999,99,99,999.99", "Rs 99,99,99,999.99"])
@pytest.mark.parametrize("boxes", [2, 4, 5, 6])
def test_every_figure_stays_inside_its_box_on_the_page(value, boxes):
    weasyprint = pytest.importorskip("weasyprint")                  # the sandbox image has it; a plain server venv may not
    doc = weasyprint.HTML(string=smara_docs.build_html({"title": "t", "blocks": [{"type": "stats", "items": row(*[value] * boxes)}]})).render()

    def walk(box):
        yield box
        for child in getattr(box, "children", []):
            yield from walk(child)

    cells = [b for b in walk(doc.pages[0]._page_box) if b.element_tag == "td"]
    assert len(cells) == boxes
    for cell in cells:
        edge = cell.content_box_x() + cell.width
        texts = [b for b in walk(cell) if hasattr(b, "text")]
        assert texts and all(t.position_x + t.width <= edge + 0.5 for t in texts)
        assert not any(re.fullmatch(r"[\d,.]{1,4}", t.text.strip()) for t in texts)     # the figure is not broken mid-way
