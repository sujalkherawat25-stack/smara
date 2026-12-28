"""A fake Swiggy for the tests: its sign-in (dynamic client registration, PKCE, rotating renewal tokens, logout) and two MCP
servers (/food, /im) that keep a cart and orders. Faults are switched on with `fail`: "401_once", "revoked" (419 on every call),
"429_once" (Retry-After in `retry_after`), "refresh_500_once", "place_502" (the order goes through, the answer is a 502),
"place_502_hidden" (the same, and the order does not show in the orders list), "unreachable" (no connection at all),
"init_502" (the handshake fails). All data is made up."""
import base64
import hashlib
import json

import httpx

BASE = "https://mcp.swiggy.test"


def challenge_of(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


ADDRESSES = [{"id": "addr-home", "addressLine": "12 Test Street, Testnagar", "phoneNumber": "0000000001", "addressTag": "Home",
              "latitude": 12.9, "longitude": 77.6},
             {"id": "addr-work", "addressLine": "4 Sample Road, Demo Park", "phoneNumber": "0000000001", "addressTag": "Work"}]


class FakeSwiggy:
    def __init__(self):
        self.n, self.access, self.refresh = 0, set(), set()
        self.registered, self.calls, self.refreshes, self.logouts = [], [], 0, 0
        self.challenge, self.fail, self.retry_after = "", set(), "2"
        self.food_cart = {"restaurant_name": "Test Dhaba", "items": [{"name": "Dal Makhani", "quantity": 2, "final_price": 300},
                                                                     {"name": "Butter Naan", "quantity": 4, "final_price": 112}],
                          "pricing": {"item_total": 412, "delivery_charge": 30, "to_pay": 462},
                          "billBreakup": [{"label": "Item Total", "value": "₹412"}, {"label": "Delivery Fee | 2.5 kms", "value": "₹30"},
                                          {"label": "GST & Other Charges", "value": "₹20"}]}
        self.im_cart = {"items": [{"itemName": "Toned Milk 500 ml", "quantity": 2, "discountedFinalPrice": 58}],
                        "billBreakdown": {"toPay": "₹ 74"}}
        self.payment_methods = ["UPI", "Cash"]
        self.orders: list[dict] = []
        self.hidden_orders: list[dict] = []

    # -------------------------------------------------- sign-in
    def issue(self) -> dict:
        self.n += 1
        at, rt = f"at-{self.n}", f"rt-{self.n}"
        self.access.add(at)
        self.refresh.add(rt)
        return {"access_token": at, "refresh_token": rt, "token_type": "Bearer", "expires_in": 432000, "scope": "mcp:tools"}

    def _auth(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/auth/register":
            self.registered.append(json.loads(req.content))
            return httpx.Response(201, json={"client_id": "client-1", "client_id_issued_at": 1})
        if path == "/auth/logout":
            self.logouts += 1
            return httpx.Response(200, json={"ok": True})
        body = json.loads(req.content)                                 # the token endpoint takes JSON
        assert req.headers.get("content-type", "").startswith("application/json")
        if body["grant_type"] == "authorization_code":
            assert body["code"] == "good-code" and challenge_of(body["code_verifier"]) == self.challenge
            assert body["redirect_uri"].endswith("/account/swiggy/callback") and body["client_id"] == "client-1"
            return httpx.Response(200, json=self.issue())
        assert body["grant_type"] == "refresh_token" and "authorization" not in req.headers
        if "refresh_500_once" in self.fail:
            self.fail.discard("refresh_500_once")
            return httpx.Response(500, json={"error": "server_error"})
        if body["refresh_token"] not in self.refresh:
            return httpx.Response(400, json={"error": "invalid_grant", "error_description": "refresh token is not valid"})
        self.refresh.discard(body["refresh_token"])                     # rotation: an old renewal token never works twice
        self.refreshes += 1
        return httpx.Response(200, json=self.issue())

    # -------------------------------------------------- MCP
    @staticmethod
    def _ok(rid, data: dict, structured: bool = True) -> httpx.Response:
        result = {"content": [{"type": "text", "text": json.dumps(data)}]}
        if structured:
            result["structuredContent"] = data
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rid, "result": result})

    def _tool(self, server: str, tool: str, a: dict) -> dict | httpx.Response:
        food = server == "/food"
        if tool == "get_addresses":
            return {"success": True, "data": {"addresses": ADDRESSES, "pagination": {"page": 1, "hasMore": False},
                                              "resolution": {"needsUserClarification": True, "candidateAddressIds": ["addr-home", "addr-work"]}}}
        if tool == "search_restaurants":
            return {"success": True, "data": {"restaurants": [
                {"id": "r1", "name": "Test Dhaba", "availabilityStatus": "OPEN", "deliveryTimeMinutes": 30},
                {"id": "r2", "name": "Closed Cafe", "availabilityStatus": "CLOSED", "nextOpenTime": "18:00"}]}}
        if tool == "search_menu":
            return {"success": True, "data": {"items": [{"name": "Dal Makhani", "price": 150, "menu_item_id": "m1",
                                                         "restaurant_id": "r1", "inStock": True}]}}
        if tool == "get_food_cart":
            assert a.get("addressId")
            return {"success": True, "data": {"data": self.food_cart, "availablePaymentMethods": self.payment_methods}}
        if tool == "update_food_cart":
            return {"success": True, "data": {"data": self.food_cart}}
        if tool == "get_cart":
            return {"success": True, "data": {**self.im_cart, "availablePaymentMethods": self.payment_methods}}
        if tool == "track_food_order":
            return {"success": True, "data": {"orders": [{"orderId": "ord-1", "orderStatus": "PREPARING", "etaText": "25 mins",
                                                          "deliveryPartner": {"name": "Rider", "phone": "0000000002"}}]}}
        if tool in ("place_food_order", "checkout"):
            assert a.get("paymentMethod") == "Cash" and a.get("addressId") in ("addr-home", "addr-work")
            total = self.food_cart["pricing"]["to_pay"] if food else 74
            order = {"orderId": f"ord-{len(self.orders) + len(self.hidden_orders) + 1}", "orderTotal": total, "isActiveOrder": True}
            if "place_502_hidden" in self.fail:
                self.hidden_orders.append(order)
                return httpx.Response(502, text="bad gateway")
            self.orders.append(order)
            if "place_502" in self.fail:
                return httpx.Response(502, text="bad gateway")
            return {"success": True, "data": {"orderId": order["orderId"], "status": "CONFIRMED", "totalAmount": total}}
        if tool in ("get_food_orders", "get_orders"):
            return {"success": True, "data": {"orders": [o for o in self.orders if o["isActiveOrder"] or not a.get("activeOnly")]}}
        return {"success": False, "error": {"message": f"Invalid tool {tool}"}}

    def _mcp(self, req: httpx.Request) -> httpx.Response:
        if "revoked" in self.fail:
            return httpx.Response(419, json={"error": "session revoked"})
        token = req.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self.access:
            return httpx.Response(401, json={"error": "unauthorized"})
        msg = json.loads(req.content)
        if "unreachable" in self.fail:
            raise httpx.ConnectError("connection refused", request=req)
        if msg["method"] == "initialize" and "init_502" in self.fail:
            return httpx.Response(502, text="bad gateway")
        if msg["method"] == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "fake"}}})
        if msg["method"] == "notifications/initialized":
            return httpx.Response(202)
        if msg["method"] == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [
                {"name": "update_food_cart", "inputSchema": {"type": "object", "required": ["restaurantId", "cartItems"]}}]}})
        tool, args = msg["params"]["name"], msg["params"]["arguments"]
        self.calls.append((req.url.path, tool, args))
        if "401_once" in self.fail:                                   # the token ran out between two calls
            self.fail.discard("401_once")
            self.access.discard(token)
            return httpx.Response(401, json={"error": "expired"})
        if "429_once" in self.fail:
            self.fail.discard("429_once")
            return httpx.Response(429, headers={"Retry-After": self.retry_after}, json={"error": "too many requests"})
        out = self._tool(req.url.path, tool, args)
        if isinstance(out, httpx.Response):
            return out
        return self._ok(msg["id"], out, structured=tool != "get_food_cart")      # one tool answers in text only

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/.well-known/"):
            return httpx.Response(404)
        if req.url.path.startswith("/auth/"):
            return self._auth(req)
        if req.url.path in ("/food", "/im"):
            return self._mcp(req)
        return httpx.Response(404)

    def placed(self, tool: str = "place_food_order") -> int:
        return sum(1 for c in self.calls if c[1] == tool)
