# Ordering food and groceries

Swiggy, Zomato, Blinkit and Zepto refuse Smara's cloud browser ("Access denied", 403): it runs from a data-centre address with
no account. Smara does not try to get past that (disguised browsers, rented home addresses, CAPTCHA solving): it breaks those
sites' terms, keeps breaking, and can get the person's own account banned. These are the routes that work within the rules.

## 1. On the person's PC (works now, Desktop 0.2.49 and later)

Settings > Connectors > **Add Swiggy** adds Swiggy's own connectors (Food, Instamart). **Sign in** opens Swiggy's sign-in in the
browser; the person types their number and OTP there and it comes back to this PC (Swiggy allows sign-in for apps on the
person's own computer). Swiggy places orders as Cash on Delivery only.

- Searching, menus and the cart run without a card. Placing an order, paying, booking, cancelling, coupons, and any tool name
  Smara does not recognise ask the owner (`native_ask_policy.routine_shop_step`).
- Before ordering, Smara shows the cart: items, quantities, prices, total with fees, address, cash on delivery.
- From WhatsApp: the hosted agent sends food and grocery orders to the PC with `run_on_pc`; the PC's approvals reach the
  phone as cards. The PC must be on.

**Zepto** (added 19 Dec 2026): Settings > Connectors > **Add Zepto** adds Zepto's own connector
(https://github.com/zeptonow/mcp), paid in cash, by UPI or card link, or from Zepto Cash. Looking, the cart and the bill preview
(`confirmOrder` false) run without a card; a real order always asks (`native_ask_policy.routine_zepto_step`). Zepto's sign-in
server refuses requests that hold `127.0.0.1`, so this sign-in comes back to `http://localhost:<port>/callback`.

## 2. Directly from the phone (needs Swiggy's OK)

Swiggy's connectors only accept sign-ins that return to Claude, ChatGPT, VS Code, Postman or the person's own computer. For
Smara's server to sign people in, Swiggy must approve Smara in its Builders Club (invite-led) and allow Smara's return address.

Apply at https://mcp.swiggy.com/builders/access/ with:
- Product: Smara, an assistant on WhatsApp and Windows for small business owners and families in India.
- Use: order food and Instamart groceries on the person's own Swiggy account; the person OKs the cart before every order;
  Cash on Delivery.
- Return address to allow: `https://ai.syntarus.com/smara/account/swiggy/callback`
- Expected use: a few orders a day at first.

When access is granted, the hosted side adds a Swiggy account link like the Google one (`server/src/accounts/google.py`):
sign in once, tokens kept encrypted, the same "cart first, then OK" card on WhatsApp.

**Zomato** publishes its own connector too, but says it is not allowing third-party apps on it yet and asks to be contacted
for integration. Worth an email; nothing to build until they say yes.

## 3. ONDC (open network)

ONDC lets any approved "buyer app" order from many restaurants and shops through one protocol (search, select, init, confirm
calls, signed with Ed25519 keys, checked against ONDC's registry). Payment and delivery are handled by the seller side.

What it takes (confirm on ONDC's own portal before acting):
- Registration as a network participant; vendor guides say a buyer app must be a **company** with PAN and TAN. Syntarus is a
  proprietorship today, so this likely needs a company first.
- Pass ONDC's sandbox checks and sign the Network Participant Agreement.
- A network fee per order (vendor figures say about 1-3%, shared with the seller app).

It is the only route that does not depend on one company's permission, but it is months, not days. Decision for the owner:
whether to register a company for it.
