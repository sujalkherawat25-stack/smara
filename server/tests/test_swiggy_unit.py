"""Swiggy from the chat, the parts that need no database: reading Swiggy's answers, what the model is shown, the card, the
clean-up of old chats, who may use it and when its tools are offered. All data is made up."""
import json
from types import SimpleNamespace

import pytest

from src.accounts import swiggy
from src.agent import policy
from src.agent.tools import SWIGGY_TOOLS, TOOL_NAMES
from src.config import Settings


def test_answers_are_read_from_structured_content_or_the_text_block():
    assert swiggy.unwrap({"structuredContent": {"success": True, "data": {"a": 1}}}) == {"success": True, "data": {"a": 1}}
    assert swiggy.unwrap({"content": [{"type": "text", "text": json.dumps({"data": {"b": 2}})}]}) == {"data": {"b": 2}}
    assert swiggy.unwrap({"content": [{"type": "text", "text": "plain words"}]}) == {"text": "plain words"}


@pytest.mark.parametrize("result", [
    {"structuredContent": {"success": False, "error": {"message": "Restaurant is closed", "reportId": "ERR-1"}}},
    {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": "Restaurant is closed"})}]},
    {"isError": True, "content": [{"type": "text", "text": "Restaurant is closed"}]},
])
def test_swiggy_saying_no_is_a_domain_error_with_its_own_words(result):
    with pytest.raises(swiggy.SwiggyError) as e:
        swiggy.unwrap(result)
    assert e.value.kind == "domain" and "closed" in str(e.value)


def test_the_model_never_sees_phone_numbers_coordinates_or_payment_links():
    out = swiggy.clean({"data": {"addresses": [{"id": "a1", "addressLine": "12 Test Street", "phoneNumber": "0000000001",
                                                "latitude": 12.9, "lng": 77.6}],
                                 "deliveryPartner": {"name": "R", "mobile": "0000000002"}, "upiIntentUrl": "upi://pay?x",
                                 "items": list(range(30))}})
    text = json.dumps(out)
    for gone in ("0000000001", "0000000002", "12.9", "77.6", "upi://"):
        assert gone not in text
    assert "12 Test Street" in text and out["data"]["items"][-1] == "... 18 more"


def test_only_open_restaurants_are_offered():
    out = swiggy.only_open({"data": {"restaurants": [{"name": "A", "availabilityStatus": "OPEN"},
                                                     {"name": "B", "availabilityStatus": "CLOSED"},
                                                     {"name": "C", "availabilityStatus": "UNAVAILABLE"}]}})
    assert [r["name"] for r in out["data"]["restaurants"]] == ["A"] and out["closed_hidden"].startswith("2 ")


def test_rupees_and_totals_in_swiggys_shapes():
    assert swiggy.rupees("₹ 1,249.50") == 1249.5 and swiggy.rupees(412) == 412.0 and swiggy.rupees({"value": 99}) == 99.0
    assert swiggy.rupees(None) is None and swiggy.rupees(True) is None
    assert swiggy.cart_total({"data": {"data": {"pricing": {"item_total": 400, "to_pay": 462}}}}) == 462
    assert swiggy.cart_total({"cartTotalAmount": "₹ 80", "billBreakdown": {"toPay": "₹ 74"}}) == 74


def test_prices_are_shown_exactly_as_swiggy_sent_them():
    assert swiggy.shown("₹ 1,249.50") == "₹ 1,249.50" and swiggy.shown(462) == "₹462" and swiggy.shown(462.5) == "₹462.5"
    assert swiggy.shown({"displayValue": "₹30 FREE"}) == "₹30 FREE" and swiggy.shown(None) is None and swiggy.shown(True) is None
    assert swiggy._total({"pricing": {"item_total": 412, "to_pay": 462.75}}) == (462.75, "₹462.75")   # never rounded
    cart = {"billBreakup": [{"label": "Item Total", "value": "₹412"}, {"title": "Delivery Fee", "amount": 30},
                            {"label": "Discount", "displayValue": "-₹50"}, {"label": "no amount"}, "junk"]}
    assert swiggy.bill_lines(cart) == ["Item Total: ₹412", "Delivery Fee: ₹30", "Discount: -₹50"]
    assert swiggy.bill_lines({"pricing": {"item_total": 412, "to_pay": 462}}) == []   # bare field names are not Swiggy's words


def test_the_card_shows_swiggys_items_total_cash_and_the_address():
    card = swiggy.card_text({"service": "food", "restaurant": "Test Dhaba",
                             "items": [{"name": "Dal", "qty": 2, "price": 300.0, "shown": "₹300"}],
                             "bill": ["Delivery Fee: ₹30"], "total": 462, "total_shown": "₹462",
                             "address": "Home: 12 Test Street", "note": "less spicy"})
    assert card.splitlines()[0] == "Place this Swiggy order?"
    for words in ("Test Dhaba", "2 x Dal  ₹300", "Delivery Fee: ₹30", "Total to pay: ₹462", "Payment: Cash on Delivery",
                  "Deliver to: Home: 12 Test Street", "Note to the restaurant: less spicy", "Powered by Swiggy"):
        assert words in card
    assert swiggy.card_text(None) == "Place this Swiggy order?"                 # never the model's words


def test_placing_an_order_waits_for_a_tap_and_only_in_the_persons_own_chat():
    owner = policy.SessionCtx(id="s", tenant_id="t", trust="TRUSTED")
    for tool in ("swiggy_food", "swiggy_instamart"):
        assert tool in TOOL_NAMES
        assert policy.pre_tool_use(owner, tool, {"action": "place_order"}, TOOL_NAMES).verdict == "approve"
        for look in ("addresses", "cart", "update_cart", "orders", "track"):
            assert policy.pre_tool_use(owner, tool, {"action": look}, TOOL_NAMES).verdict == "allow"
        for trust in ("SYSTEM", "UNTRUSTED"):
            other = policy.SessionCtx(id="s", tenant_id="t", trust=trust)
            assert policy.pre_tool_use(other, tool, {"action": "cart"}, TOOL_NAMES).verdict == "deny"
    assert "Swiggy" in policy.approval_text("swiggy_food", {"_order": {"service": "food", "items": [], "total": 1}})


def test_swiggy_tools_are_offered_only_to_a_person_who_connected_it():
    from src import agent_loop as al
    from test_talk_like_a_person import user
    app = SimpleNamespace(state=SimpleNamespace(settings=Settings()))
    names = lambda on: {t["function"]["name"] for t in al.offered(app, [user("order food")], on)}
    assert not names(False) & SWIGGY_TOOLS and "connect_account" in names(False) and "run_on_pc" in names(False)
    assert SWIGGY_TOOLS <= names(True)


def test_a_turn_that_used_swiggy_is_known_and_its_answers_are_scrubbed():
    msgs = [{"role": "user", "content": "order dal"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "swiggy_food", "arguments": json.dumps({"action": "cart", "address_id": "addr-home"})}},
                {"id": "c2", "type": "function", "function": {"name": "get_current_time", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"address": "12 Test Street"})},
            {"role": "tool", "tool_call_id": "c2", "content": json.dumps({"now": "10:00"})}]
    assert swiggy.used_in_turn(msgs)
    assert not swiggy.used_in_turn(msgs + [{"role": "user", "content": "thanks"}])
    out, n = swiggy.scrub(msgs)
    assert n == 1 and "12 Test Street" not in json.dumps(out) and "10:00" in json.dumps(out)
    assert json.loads(out[1]["tool_calls"][0]["function"]["arguments"]) == {"action": "cart"}
    assert swiggy.scrub(out)[1] == 0                                              # once only
    talk = msgs + [{"role": "assistant", "content": "Your cart: Dal, Rs 300."}, {"role": "user", "content": "what time is it"},
                   {"role": "assistant", "content": "10:00."}]
    out, n = swiggy.scrub(talk)
    assert n == 2 and out[4]["content"] == swiggy.CHAT_REMOVED and out[6]["content"] == "10:00."   # only the Swiggy turn's reply
    assert out[0]["content"] == "order dal"                                       # the person's words stay


def _turn(*results) -> list:
    msgs = [{"role": "user", "content": "order"}]
    for i, (name, args, result) in enumerate(results):
        msgs += [{"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {
                     "name": name, "arguments": json.dumps(args)}}]},
                 {"role": "tool", "tool_call_id": f"c{i}", "content": json.dumps(result)}]
    return msgs


def test_powered_by_swiggy_is_added_where_swiggys_results_are_shown():
    food = _turn(("swiggy_food", {"action": "cart"}, {"items": ["Dal"]}))
    assert swiggy.brand_footer(food, "Your cart has Dal.") == "\n\nPowered by Swiggy"
    assert swiggy.brand_footer(food, "Your cart. Powered by Swiggy") == ""       # already said
    both = _turn(("swiggy_food", {"action": "cart"}, {"items": ["Dal"]}), ("swiggy_instamart", {"action": "search"}, {"products": ["Milk"]}))
    assert swiggy.brand_footer(both, "Here.") == "\n\nPowered by Swiggy\nPowered by Instamart"
    only_errors = _turn(("swiggy_food", {"action": "cart"}, {"error": "Swiggy is not connected", "needs": "connect_account"}))
    assert swiggy.brand_footer(only_errors, "Connect Swiggy first.") == ""
    assert swiggy.brand_footer(food + [{"role": "user", "content": "thanks"}], "Welcome.") == ""   # a later turn
    assert swiggy.brand_footer(_turn(("get_current_time", {}, {"now": "10:00"})), "10:00") == ""


def test_an_order_that_did_not_happen_is_known():
    place = {"action": "place_order", "address_id": "a"}
    assert swiggy.order_failed(_turn(("swiggy_food", place, {"error": "the owner rejected this action"})))
    assert swiggy.order_failed(_turn(("swiggy_food", place, {"ordered": False, "error": "Nothing was ordered: ..."})))
    assert not swiggy.order_failed(_turn(("swiggy_food", place, {"ordered": True, "order_id": "o1"})))
    assert not swiggy.order_failed(_turn(("swiggy_food", place, {"ordered": "unclear", "note": "check the app"})))
    assert not swiggy.order_failed(_turn(("swiggy_food", place, {"error": "give address_id"})))   # not an order yet
    assert not swiggy.order_failed(_turn(("swiggy_food", {"action": "cart"}, {"ordered": False})))


def test_swiggys_discovery_may_only_point_at_swiggy():
    assert swiggy._same_site("https://auth.swiggy.com/token", "https://mcp.swiggy.com")
    assert not swiggy._same_site("https://evil.example/auth/token", "https://mcp.swiggy.com")
    assert not swiggy._same_site("http://mcp.swiggy.com/auth/token", "https://mcp.swiggy.com")


def test_disconnect_words():
    for said in ("disconnect swiggy", "Remove Swiggy", "unlink instamart", "disconnect swiggy account."):
        assert swiggy.DISCONNECT.match(said), said
    for said in ("swiggy se khana mangao", "disconnect google", "sign out of swiggy"):
        assert not swiggy.DISCONNECT.match(said), said


def test_settings_read_the_swiggy_server_and_stay_off_without_it(monkeypatch):
    from src.config import load_settings
    monkeypatch.setenv("SWIGGY_BASE_URL", "https://mcp.swiggy.test/")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://x.test/smara")
    on = load_settings()
    assert on.swiggy_base_url == "https://mcp.swiggy.test"
    app = SimpleNamespace(state=SimpleNamespace(settings=on))
    assert swiggy.configured(app) and swiggy.redirect_uri(app) == "https://x.test/smara/account/swiggy/callback"
    assert not swiggy.configured(SimpleNamespace(state=SimpleNamespace(settings=Settings())))


def test_cash_on_delivery_is_told_apart_from_a_qr_code():
    assert swiggy._cash_ok({"availablePaymentMethods": ["UPI", "Cash"]})
    assert swiggy._cash_ok({"availablePaymentMethods": [{"id": "COD", "name": "Cash on Delivery"}]})
    assert not swiggy._cash_ok({"availablePaymentMethods": ["UPI", "PayWithQRCode", "qr_code"]})
    assert swiggy._cash_ok({})                                                    # not listed: Swiggy itself decides
