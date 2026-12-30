"""Which browser steps run on their own and which must go through browser_act_confirmed. Made-up elements only; no browser."""
import pytest

from smara.native_browser_policy import host_of, kind_of, refusal, site_of


def facts(**values):
    """What ManagedBrowser.inspect reports for one control (an ordinary text box unless a test says otherwise)."""
    base = {"tag": "input", "type": "text", "role": "", "method": "", "formAction": "", "inForm": False, "ac": "", "name": "", "label": "",
            "frame": "http://shop.test/", "framed": False, "editable": False, "button": False, "words": ""}
    return {**base, **values}


def button(**values):
    return facts(**{"tag": "button", "type": "submit", "button": True, **values})


def check(action, label, element, value=None, host="shop.test"):
    return refusal(action, value, label, element, host)


@pytest.mark.parametrize("label", ["Send", "Send message", "Submit", "Pay now", "Place order", "Delete", "Remove item", "Publish", "Post",
                                   "Confirm", "Sign out", "Log out", "Approve", "Accept", "Upload", "E-file return", "Checkout", "Buy now", "Share", "Reply"])
def test_a_button_named_like_an_outward_step_asks(label):
    code, text = check("click", label, button(type="button"))
    assert code == "critical" and "browser_act_confirmed" in text and label.lower().split()[0].strip("-") in text.lower()


@pytest.mark.parametrize("label", ["Search", "Find", "About us", "Reviews", "Next page", "Add to cart", "Show more", "Colour: red", "Filters", "Menu", "Open", "Details",
                                   "Language & format", "Date format", "Format"])
def test_ordinary_controls_run_without_asking(label):
    assert check("click", label, button(type="button")) is None
    assert check("click", label, facts(tag="a", type="", role="link")) is None


def test_an_icon_button_is_judged_by_its_title_or_name_when_it_has_no_words():
    assert check("click", "", button(type="button", words="delete-row")) is not None
    assert check("click", "", button(type="button", words="sendButton"))[0] == "critical"
    assert check("click", "", button(type="button", words="menu toggle")) is None


def test_a_submit_in_a_post_form_asks_but_a_plain_get_search_form_does_not():
    posted = check("click", "Save my note", button(inForm=True, method="post", formAction="http://shop.test/contact"))
    assert posted[0] == "form" and "shop.test" in posted[1] and "POST" in posted[1] and "browser_act_confirmed" in posted[1]
    assert check("click", "Find", button(inForm=True, method="get", formAction="http://shop.test/search")) is None
    assert check("click", "Find", facts(type="submit", button=True, inForm=True, method="get")) is None
    # a button that is not a submit button still belongs to the form that would send
    assert check("click", "Add a row", button(type="button", inForm=True, method="post"))[0] == "form"
    # a form sent to another site names that site
    other = check("click", "Go", button(inForm=True, method="post", formAction="https://pay.example.org/charge"))
    assert "pay.example.org" in other[1]
    # filling a box in a post form is only typing; the sending step is the button
    assert check("fill", "Your message", facts(inForm=True, method="post"), "hello") is None


def test_the_names_of_text_boxes_and_tick_boxes_are_not_tested_for_send_words():
    assert check("fill", "Email address", facts(type="email"), "asha@example.test") is None
    assert check("fill", "Reply to", facts(tag="textarea", type="textarea"), "ok") is None
    assert check("click", "Email address", facts(type="email")) is None
    assert check("check", "Email me offers", facts(type="checkbox")) is None
    assert check("check", "I accept the terms", facts(type="checkbox")) is None
    assert check("select", "Send to", facts(tag="select", type="select-one"), "Home") is None


def test_kinds():
    assert kind_of(facts(type="search")) == "entry" and kind_of(facts(tag="textarea")) == "entry" and kind_of(facts(editable=True, tag="div")) == "entry"
    assert kind_of(facts(type="checkbox")) == "toggle" and kind_of(facts(tag="div", role="switch")) == "toggle"
    assert kind_of(facts(tag="select")) == "choice"
    assert kind_of(button()) == "control" and kind_of(facts(tag="a", type="", role="link")) == "control" and kind_of(facts(type="submit", button=True)) == "control"


@pytest.mark.parametrize("element", [
    facts(type="password"),
    facts(ac="one-time-code", name="code"),
    facts(ac="cc-number"),
    facts(name="otp login otp"),
    facts(label="enter your upi pin"),
    facts(name="pan_number", label="pan number"),
    facts(label="aadhaar number"),
    facts(name="account_no", label="bank account number"),
    facts(label="cvv"),
    facts(framed=True, frame="https://checkout.example.test/pay"),
])
def test_secret_looking_boxes_are_never_typed_into_and_a_click_asks(element):
    typing = check("fill", "Box", element, "12345")
    assert typing is not None and typing[0] in {"secret", "password"}
    assert "browser_act_confirmed" not in typing[1]            # typing there is refused by both tools: the text sends the model elsewhere
    clicking = check("click", "Box", element)
    assert clicking is not None and ("browser_act_confirmed" in clicking[1] or clicking[0] == "password")


def test_a_delivery_pincode_or_an_ordinary_name_is_not_a_secret():
    assert check("fill", "Pincode", facts(name="pincode", label="delivery pincode"), "380001") is None
    assert check("fill", "Panel name", facts(name="panel", label="panel name"), "Left") is None
    assert check("fill", "Company", facts(name="company", label="company span"), "Acme") is None


def test_a_password_box_points_to_the_saved_login_and_a_file_box_to_the_upload_tool():
    code, text = check("fill", "Your password", facts(type="password"), "x")
    assert code == "password" and "browser_login" in text and "browser_handoff" in text
    code, text = check("click", "Choose file", facts(type="file"))
    assert code == "file" and "browser_upload" in text


def test_a_card_number_typed_into_any_box_asks():
    code, text = check("fill", "Notes", facts(), "4111 1111 1111 1111")
    assert code == "card" and "browser_act_confirmed" in text
    assert check("fill", "Notes", facts(), "4111-1111-1111-1112") is None            # fails the Luhn check: just a number
    assert check("fill", "Notes", facts(), "order 12 of 4000") is None
    assert check("select", "Plan", facts(tag="select"), "5500 0000 0000 0004")[0] == "card"


def test_a_line_break_in_a_box_asks_because_enter_can_send():
    code, text = check("fill", "Message", facts(tag="textarea"), "hello\nworld")
    assert code == "line_break" and "browser_act_confirmed" in text
    assert check("fill", "Message", facts(tag="textarea"), "hello world") is None


def test_the_reason_does_not_repeat_a_secret_that_is_in_the_label():
    _, text = check("click", "Pay 4111 1111 1111 1111", button(type="button"))
    assert "4111 1111 1111 1111" not in text


def test_hosts_and_sites():
    assert host_of("https://www.Shop.test/a?b=1") == "shop.test" and host_of("") == "this page"
    assert site_of("api.shop.test") == site_of("www.shop.test") == "shop.test"
    assert site_of("shop.co.in") == "shop.co.in" and site_of("www.shop.co.in") == "shop.co.in"
    assert site_of("127.0.0.1") == "127.0.0.1" and site_of("localhost") == "localhost"


def test_formatting_a_disk_on_a_page_still_asks():
    code, _ = check("click", "Format drive", button(type="button"))
    assert code == "critical"
    assert check("click", "Format SD card and send", button(type="button"))[0] == "critical"


@pytest.mark.parametrize("label,words", [("Apply filter", ""), ("Apply filters (3)", ""), ("Apply", "applyFilters"), ("Sort: apply", ""),
                                         ("Apply", "price-range-apply")])
def test_apply_on_a_filter_or_a_sort_runs_without_asking(label, words):
    """It only changes what the page shows (30 Dec 2026: "Apply filter" asked the owner)."""
    assert check("click", label, button(type="button", words=words)) is None


@pytest.mark.parametrize("label,words", [("Apply now", ""), ("Easy Apply", "jobApply"), ("Apply coupon", ""), ("Apply", ""), ("Save filter", ""),
                                         ("Submit filters", ""), ("Update cart", "")])
def test_apply_for_anything_else_and_saving_a_filter_still_ask(label, words):
    assert check("click", label, button(type="button", words=words))[0] == "critical"
