"""The last button of an order or a payment waits for the owner whatever it is called; looking around does not."""
import pytest

from src.agent.policy import SessionCtx, pre_tool_use, sensitive_step
from src.agent.tools import TOOL_NAMES


def click(control, page="https://shop.example/cart"):
    ctx = SessionCtx(id="s", tenant_id="t", trust="TRUSTED", controls=f"[7] {control}", page=page, url=page)
    return pre_tool_use(ctx, "browser_step", {"action": "click", "ref": "7"}, TOOL_NAMES).verdict


@pytest.mark.parametrize("name", ["Confirm", "Confirm & Pay", "Proceed", "Proceed to next step", "Yes, continue", "I agree", "Generate IRN", "Issue refund",
                                  "भुगतान करें", "पुष्टि करें", "ऑर्डर करें", "अभी खरीदें", "आगे बढ़ें", "जमा करें", "Bhugtan karein", "Order karein", "ચૂકવણી કરો", "செலுத்து"])
def test_agreeing_waits_for_the_owner(name):
    assert click(f'button "{name}"') == "approve"


@pytest.mark.parametrize("control", ['button "Menu"', 'button "Show more"', 'button "Confirm location"', 'button "Apply filters"', 'button "Add to cart"', 'button "खोजें"',
                                     'button "और देखें"', 'button "मेनू"', 'link "Proceed"', 'link "समाचार"', 'option "Confirm"', 'tab "भाषा"', 'button "Continue"', 'button "Café"'])
def test_looking_around_does_not(control):
    assert click(control) == "allow"


def test_typing_in_a_box_named_confirm_is_not_a_button():
    ctx = SessionCtx(id="s", tenant_id="t", trust="TRUSTED", controls='[7] textbox "Confirm email"', page="", url="")
    assert not sensitive_step({"action": "fill", "ref": "7", "value": "a@b.in"}, ctx)
