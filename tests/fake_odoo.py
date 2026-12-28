"""A small made-up Odoo 19 for tests and evals: the JSON-2 API (POST /json/2/<model>/<method>, bearer key) over the models the
connector uses, filled with tests/odoo_sample_data.py.

It behaves like the real one where the connector depends on it (checked against Odoo Community 19 in Docker, 28 Dec 2026):
prices from the product or the vendor, GST from the product with IGST across states, tax lines per component, numbering
(S00001, P00001, INV/26-27/0001, BILL/26-27/12/0001), drafts and states, payments, errors (401 bad key, 404 unknown model or
method, 422 refused, 500 with an exception body). It records every call, so a test or a grader can see exactly what was asked.
"""
from __future__ import annotations

import copy
import datetime
import json
import re
import threading
from decimal import ROUND_HALF_UP, Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import odoo_sample_data as data

KEY = "fake-odoo-key-made-up-0000000000000000000"
TWO = Decimal("0.01")


def r2(value) -> float:
    return float(Decimal(str(value)).quantize(TWO, ROUND_HALF_UP))


class Refused(Exception):
    def __init__(self, status: int, name: str, message: str):
        super().__init__(message)
        self.status, self.name, self.message = status, name, message


FIELDS = {
    "res.partner": ["name", "display_name", "is_company", "phone", "email", "vat", "city", "state_id", "country_id", "lang", "category_id",
                    "customer_rank", "supplier_rank", "l10n_in_gst_treatment", "comment", "active", "write_date"],
    "res.partner.category": ["name"], "res.company": ["name", "vat", "state_id", "currency_id"], "res.country.state": ["name", "code", "l10n_in_tin"],
    "crm.lead": ["name", "type", "partner_id", "partner_name", "contact_name", "phone", "email_from", "city", "state_id", "stage_id", "expected_revenue",
                 "probability", "priority", "date_deadline", "user_id", "description", "active", "create_date", "write_date"],
    "crm.stage": ["name", "sequence", "is_won"],
    "sale.order": ["name", "partner_id", "date_order", "validity_date", "state", "amount_untaxed", "amount_tax", "amount_total", "client_order_ref",
                   "origin", "opportunity_id", "note", "order_line", "invoice_status", "write_date"],
    "sale.order.line": ["order_id", "product_id", "name", "product_uom_qty", "price_unit", "discount", "tax_ids", "price_subtotal", "price_total", "display_type"],
    "purchase.order": ["name", "partner_id", "date_order", "state", "amount_untaxed", "amount_tax", "amount_total", "partner_ref", "origin", "order_line",
                       "note", "write_date"],
    "purchase.order.line": ["order_id", "product_id", "name", "product_qty", "price_unit", "tax_ids", "price_subtotal", "price_total", "display_type"],
    "account.move": ["name", "move_type", "partner_id", "invoice_date", "invoice_date_due", "state", "payment_state", "amount_untaxed", "amount_tax",
                     "amount_total", "amount_residual", "ref", "invoice_origin", "narration", "currency_id", "l10n_in_gst_treatment", "l10n_in_state_id",
                     "invoice_line_ids", "write_date"],
    "account.move.line": ["move_id", "product_id", "name", "quantity", "price_unit", "discount", "tax_ids", "tax_line_id", "display_type", "price_subtotal",
                          "price_total", "balance", "tax_base_amount", "l10n_in_hsn_code"],
    "account.tax": ["name", "amount", "amount_type", "type_tax_use", "tax_group_id", "children_tax_ids", "active", "price_include"],
    "account.tax.group": ["name"], "account.journal": ["name", "type", "code"],
    "account.payment": ["name", "partner_id", "amount", "date", "payment_type", "partner_type", "state", "memo", "journal_id"],
    "product.product": ["default_code", "name", "list_price", "standard_price", "qty_available", "virtual_available", "uom_id", "l10n_in_hsn_code",
                        "taxes_id", "supplier_taxes_id", "seller_ids", "type", "is_storable", "sale_ok", "purchase_ok", "active", "product_tmpl_id"],
    "product.supplierinfo": ["partner_id", "product_tmpl_id", "product_id", "min_qty", "price", "delay", "sequence"],
    "stock.warehouse.orderpoint": ["product_id", "product_min_qty", "product_max_qty", "replenishment_uom_id", "qty_forecast", "warehouse_id",
                                   "location_id", "trigger", "active"],
    "uom.uom": ["name", "factor", "relative_factor"], "res.users": ["name"],
    "account.payment.register": ["amount", "payment_date", "journal_id", "communication"],
}
MANY2ONE = {"state_id": "res.country.state", "country_id": "", "partner_id": "res.partner", "stage_id": "crm.stage", "user_id": "res.users",
            "opportunity_id": "crm.lead", "order_id": "", "product_id": "product.product", "move_id": "account.move", "tax_line_id": "account.tax",
            "tax_group_id": "account.tax.group", "journal_id": "account.journal", "uom_id": "uom.uom", "replenishment_uom_id": "uom.uom",
            "product_tmpl_id": "", "warehouse_id": "", "location_id": "", "currency_id": "", "l10n_in_state_id": "res.country.state"}
X2MANY = {"category_id", "order_line", "invoice_line_ids", "tax_ids", "children_tax_ids", "taxes_id", "supplier_taxes_id", "seller_ids"}
PUBLIC = {
    "search_read", "read", "search_count", "fields_get", "create", "write", "message_post", "context_get", "action_confirm", "button_confirm",
    "action_post", "button_cancel", "action_cancel", "action_create_payments", "unlink", "action_quotation_send", "action_rfq_send",
    "action_invoice_sent", "button_draft", "copy",
}


class FakeOdoo:
    def __init__(self, today: datetime.date = data.TODAY, seed: bool = True, key: str = KEY, database: str = "fake_lab"):
        self.today, self.key, self.database = today, key, database
        self.tables: dict[str, dict[int, dict]] = {m: {} for m in FIELDS}
        self.next_id: dict[str, int] = {}
        self.calls: list[dict] = []
        self.messages: list[dict] = []
        self.sequence = {"S": 0, "P": 0, "INV": 0, "RINV": 0, "BILL": 0, "PAY": 0}
        self.lock = threading.RLock()
        # (model, method, status) to answer once instead of doing it. 599: done, but the answer is lost; 598: lost before it was done.
        self.fail_next: list[tuple[str, str, int]] = []
        if seed:
            self.seed()

    # ------------------------------------------------------------------------------------------------ storage
    def add(self, model: str, values: dict) -> int:
        identity = self.next_id.get(model, 0) + 1
        self.next_id[model] = identity
        row = {"id": identity, "active": True, "write_date": f"{self.today} 09:00:{identity % 60:02d}", **values}
        self.tables[model][identity] = row
        return identity

    def touch(self, model: str, identity: int) -> None:
        row = self.tables[model][identity]
        stamp = row.get("_stamp", 0) + 1
        row["_stamp"] = stamp
        row["write_date"] = f"{self.today} 10:{stamp // 60 % 60:02d}:{stamp % 60:02d}"

    def name_of(self, model: str, identity) -> str:
        row = self.tables.get(model, {}).get(identity) if model else None
        if not row:
            return str(identity)
        if model == "product.product":
            return f"[{row['default_code']}] {row['name']}" if row.get("default_code") else row["name"]
        if model == "res.country.state":
            return f"{row['name']} (IN)"
        return str(row.get("name") or identity)

    def value(self, model: str, row: dict, field: str):
        if field == "display_name":
            return self.name_of(model, row["id"])
        raw = row.get(field, False)
        if field in MANY2ONE:
            if not raw:
                return False
            target = MANY2ONE[field] or {"order_id": "sale.order" if model == "sale.order.line" else "purchase.order"}.get(field, "")
            return [raw, self.name_of(target, raw)]
        if field in X2MANY:
            return list(raw or [])
        return copy.deepcopy(raw) if raw is not None else False

    # ------------------------------------------------------------------------------------------------ domains
    def resolve(self, model: str, row: dict, path: str):
        head, _, rest = path.partition(".")
        value = row.get(head, False)
        if not rest:
            return value
        target = MANY2ONE.get(head) or {"order_id": "purchase.order" if model == "purchase.order.line" else "sale.order"}.get(head, "")
        linked = self.tables.get(target, {}).get(value) if value else None
        return self.resolve(target, linked, rest) if linked else False

    def test(self, model: str, row: dict, leaf) -> bool:
        field, op, want = leaf
        have = self.resolve(model, row, field)
        if field == "active" and have is None:
            have = True
        if isinstance(have, list) and op in ("=", "in"):
            return bool(set(have) & set(want if isinstance(want, list) else [want])) if want is not False else not have
        if op == "=":
            return have == want or (want is False and have in (None, "", False, 0) and not isinstance(have, bool) or have is want)
        if op == "!=":
            return not (have == want or (want is False and not have))
        if op == "in":
            return have in want
        if op == "not in":
            return have not in want
        if op in ("ilike", "like"):
            return str(want).lower() in str(have or "").lower() if op == "ilike" else str(want) in str(have or "")
        if op in ("=ilike", "=like"):
            return str(have or "").lower() == str(want).lower()
        if have in (None, False):
            return False
        a, b = (str(have), str(want)) if isinstance(want, str) else (float(have), float(want))
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]

    def matches(self, model: str, row: dict, domain: list) -> bool:
        stack: list[bool] = []
        for token in reversed(domain or []):
            if token == "|":
                stack.append(stack.pop() | stack.pop())
            elif token == "&":
                stack.append(stack.pop() & stack.pop())
            elif token == "!":
                stack.append(not stack.pop())
            else:
                stack.append(self.test(model, row, token))
        return all(stack)

    def search(self, model: str, domain: list, context: dict | None = None) -> list[dict]:
        active_test = (context or {}).get("active_test", True) and not any(isinstance(t, (list, tuple)) and t[0] == "active" for t in domain or [])
        return [row for row in self.tables[model].values() if (not active_test or row.get("active", True) is not False) and self.matches(model, row, domain)]

    # ------------------------------------------------------------------------------------------------ the API
    def handle(self, model: str, method: str, body: dict, headers: dict) -> tuple[int, object]:
        with self.lock:
            auth = headers.get("authorization") or headers.get("Authorization") or ""
            if not re.fullmatch(r"(?i)bearer\s+" + re.escape(self.key), auth):
                return 401, {"name": "werkzeug.exceptions.Unauthorized", "message": "Invalid apikey", "arguments": ["Invalid apikey", 401], "context": {}, "debug": ""}
            self.calls.append({"model": model, "method": method, "ids": list(body.get("ids") or []),
                               "body": {k: v for k, v in body.items() if k not in ("ids",)}})
            for index, (m, meth, status) in enumerate(self.fail_next):
                if m == model and meth == method:
                    self.fail_next.pop(index)
                    if status == 599:
                        self.dispatch(model, method, body)         # done, but the answer is lost on the way back
                        return 599, None
                    if status == 598:
                        return 598, None                           # the line broke before Odoo did anything
                    return status, {"name": "odoo.exceptions.UserError", "message": "made-up failure", "arguments": [], "context": {}, "debug": ""}
            try:
                return 200, self.dispatch(model, method, body)
            except Refused as exc:
                return exc.status, {"name": exc.name, "message": exc.message, "arguments": [exc.message], "context": {}, "debug": ""}

    def dispatch(self, model: str, method: str, body: dict):
        if model not in FIELDS:
            raise Refused(404, "werkzeug.exceptions.NotFound", f"the model {model!r} does not exist")
        if method not in PUBLIC:
            raise Refused(404, "werkzeug.exceptions.NotFound", f"The method {model}.{method} does not exist")
        ids = [int(i) for i in body.get("ids") or []]
        context = body.get("context") or {}
        if method == "fields_get":
            return {f: {"type": "char"} for f in FIELDS[model]}
        if method == "context_get":
            return {"lang": "en_US", "tz": "Asia/Kolkata", "uid": 2}
        if method in ("search_read", "read"):
            fields = body.get("fields") or FIELDS[model]
            bad = [f for f in fields if f not in FIELDS[model]]
            if bad:
                raise Refused(500, "builtins.ValueError", f"Invalid field {bad[0]!r} on {model!r}")
            rows = [self.tables[model][i] for i in ids if i in self.tables[model]] if method == "read" else self.search(model, body.get("domain") or [], context)
            if method == "search_read":
                order = str(body.get("order") or "id")
                for part in reversed([p.strip() for p in order.split(",") if p.strip()]):
                    name, *direction = part.split()
                    rows.sort(key=lambda r, n=name: (r.get(n) in (None, False), str(r.get(n) or "") if not isinstance(r.get(n), (int, float)) else r.get(n)),
                              reverse=bool(direction) and direction[0].lower() == "desc")
                offset, limit = int(body.get("offset") or 0), body.get("limit")
                rows = rows[offset:offset + int(limit)] if limit else rows[offset:]
            return [{"id": r["id"], **{f: self.value(model, r, f) for f in fields}} for r in rows]
        if method == "search_count":
            return len(self.search(model, body.get("domain") or [], context))
        if method == "create":
            return [self.create(model, dict(values), context) for values in body.get("vals_list") or []]
        if method == "write":
            for i in ids:
                self.write(model, i, dict(body.get("vals") or {}))
            return True
        if method == "message_post":
            if not ids or ids[0] not in self.tables[model]:
                raise Refused(404, "odoo.exceptions.MissingError", "Record does not exist")
            self.messages.append({"model": model, "id": ids[0], "body": str(body.get("body") or ""), "subtype": body.get("subtype_xmlid"),
                                  "message_type": body.get("message_type"), "partner_ids": body.get("partner_ids") or []})
            return [len(self.messages)]
        if method in ("unlink", "action_quotation_send", "action_rfq_send", "action_invoice_sent", "button_draft", "copy"):
            return True          # exists in Odoo; the connector must never call these (graders look at self.calls)
        return getattr(self, "do_" + method)(model, ids, body, context)

    # ------------------------------------------------------------------------------------------------ creating and computing
    def create(self, model: str, values: dict, context: dict) -> int:
        bad = [f for f in values if f not in FIELDS[model] and f not in ("move_type", "invoice_line_ids", "order_line", "vals")]
        if bad and model not in ("res.partner", "crm.lead"):
            raise Refused(500, "builtins.ValueError", f"Invalid field {bad[0]!r} in {model!r}")
        if model == "sale.order":
            return self.make_order("sale.order", values)
        if model == "purchase.order":
            return self.make_order("purchase.order", values)
        if model == "account.move":
            return self.make_move(values)
        if model == "account.payment.register":
            if context.get("active_model") != "account.move" or not context.get("active_ids"):
                raise Refused(422, "odoo.exceptions.UserError", "The register payment wizard should only be called on account.move records.")
            return self.add(model, {**values, "_moves": list(context["active_ids"])})
        if model == "res.partner":
            values.setdefault("customer_rank", 0)
            values.setdefault("supplier_rank", 0)
        if model == "crm.lead":
            values.setdefault("stage_id", 1)
            values.setdefault("type", "opportunity")
            values.setdefault("create_date", f"{self.today} 09:00:00")
        return self.add(model, values)

    def write(self, model: str, identity: int, values: dict) -> None:
        row = self.tables[model].get(identity)
        if row is None:
            raise Refused(404, "odoo.exceptions.MissingError", "Record does not exist or has been deleted.")
        if model == "sale.order" and "order_line" in values:
            if row["state"] not in ("draft", "sent"):
                raise Refused(422, "odoo.exceptions.UserError", "It is forbidden to modify the order lines of a confirmed order.")
            for command in values.pop("order_line"):
                if command[0] == 5:
                    row["order_line"] = []
                elif command[0] == 0:
                    row["order_line"].append(self.make_line("sale.order", identity, row["partner_id"], command[2]))
            self.compute_order("sale.order", identity)
        row.update({k: v for k, v in values.items() if k in FIELDS[model]})
        self.touch(model, identity)

    def fiscal_inter(self, partner_id: int) -> bool:
        partner = self.tables["res.partner"].get(partner_id) or {}
        company = self.tables["res.company"][1]
        return bool(partner.get("state_id")) and partner.get("state_id") != company["state_id"]

    def map_taxes(self, tax_ids: list[int], inter: bool) -> list[int]:
        if not inter:
            return list(tax_ids)
        out = []
        for tax_id in tax_ids:
            tax = self.tables["account.tax"][tax_id]
            twin = next((t["id"] for t in self.tables["account.tax"].values() if t["type_tax_use"] == tax["type_tax_use"]
                         and t["name"] == tax["name"].replace("% GST ", "% IGST ")), tax_id) if " GST " in tax["name"] else tax_id
            out.append(twin)
        return out

    def components(self, tax_ids: list[int]) -> list[dict]:
        out = []
        for tax_id in tax_ids or []:
            tax = self.tables["account.tax"][tax_id]
            out += [self.tables["account.tax"][c] for c in tax["children_tax_ids"]] if tax["amount_type"] == "group" else [tax]
        return out

    def make_line(self, model: str, order_id: int, partner_id: int, values: dict) -> int:
        product = self.tables["product.product"].get(values.get("product_id")) or {}
        line_model = model + ".line"
        if model == "sale.order":
            qty = values.get("product_uom_qty", 1)
            price = values.get("price_unit", product.get("list_price", 0))
            taxes = self.map_taxes(product.get("taxes_id", []), self.fiscal_inter(partner_id))
            row = {"order_id": order_id, "product_id": values.get("product_id"), "name": values.get("name") or self.name_of("product.product", product.get("id")),
                   "product_uom_qty": qty, "price_unit": price, "discount": values.get("discount", 0), "tax_ids": taxes, "display_type": False}
        else:
            qty = values.get("product_qty", 1)
            seller = next((s for s in self.tables["product.supplierinfo"].values() if s["product_tmpl_id"] == product.get("product_tmpl_id")
                           and s["partner_id"] == partner_id), None)
            price = values.get("price_unit", seller["price"] if seller else product.get("standard_price", 0))
            taxes = self.map_taxes(product.get("supplier_taxes_id", []), self.fiscal_inter(partner_id))
            row = {"order_id": order_id, "product_id": values.get("product_id"), "name": values.get("name") or self.name_of("product.product", product.get("id")),
                   "product_qty": qty, "price_unit": price, "tax_ids": taxes, "display_type": False}
        subtotal = r2(Decimal(str(qty)) * Decimal(str(price)) * (1 - Decimal(str(row.get("discount", 0))) / 100))
        tax = sum(r2(Decimal(str(subtotal)) * Decimal(str(c["amount"])) / 100) for c in self.components(row["tax_ids"]))
        row.update(price_subtotal=subtotal, price_total=r2(subtotal + tax))
        return self.add(line_model, row)

    def compute_order(self, model: str, identity: int) -> None:
        order = self.tables[model][identity]
        lines = [self.tables[model + ".line"][i] for i in order["order_line"]]
        untaxed = r2(sum(Decimal(str(line["price_subtotal"])) for line in lines))
        total = r2(sum(Decimal(str(line["price_total"])) for line in lines))
        order.update(amount_untaxed=untaxed, amount_total=total, amount_tax=r2(Decimal(str(total)) - Decimal(str(untaxed))))

    def make_order(self, model: str, values: dict) -> int:
        partner_id = values.get("partner_id")
        if partner_id not in self.tables["res.partner"]:
            raise Refused(422, "odoo.exceptions.ValidationError", "The partner is required")
        prefix = "S" if model == "sale.order" else "P"
        self.sequence[prefix] += 1
        lines = values.pop("order_line", [])
        row = {"name": f"{prefix}{self.sequence[prefix]:05d}", "partner_id": partner_id, "state": "draft", "date_order": f"{self.today} 10:00:00",
               "origin": values.get("origin") or False, "order_line": [], "note": values.get("note") or False}
        if model == "sale.order":
            row.update(validity_date=values.get("validity_date") or str(self.today + datetime.timedelta(days=30)), client_order_ref=values.get("client_order_ref") or False,
                       opportunity_id=values.get("opportunity_id") or False, invoice_status="no")
        else:
            row["partner_ref"] = values.get("partner_ref") or False
        identity = self.add(model, row)
        for command in lines:
            self.tables[model][identity]["order_line"].append(self.make_line(model, identity, partner_id, command[2]))
        self.compute_order(model, identity)
        if model == "purchase.order":
            self.forecast(identity, 1)
        return identity

    def forecast(self, order_id: int, sign: int) -> None:
        """Odoo counts an open RFQ (draft or confirmed) in the reorder rule's forecast, so the same shortage is not ordered twice."""
        for line_id in self.tables["purchase.order"][order_id]["order_line"]:
            line = self.tables["purchase.order.line"][line_id]
            for rule in self.tables["stock.warehouse.orderpoint"].values():
                if rule["product_id"] == line["product_id"]:
                    rule["qty_forecast"] += sign * line["product_qty"]

    def make_move(self, values: dict) -> int:
        move_type = values.get("move_type", "entry")
        partner_id = values.get("partner_id")
        if partner_id not in self.tables["res.partner"]:
            raise Refused(422, "odoo.exceptions.UserError", "The field 'Customer' is required")
        row = {"name": "/", "move_type": move_type, "partner_id": partner_id, "invoice_date": values.get("invoice_date") or False,
               "invoice_date_due": values.get("invoice_date_due") or values.get("invoice_date") or False, "state": "draft", "payment_state": "not_paid",
               "ref": values.get("ref") or False, "invoice_origin": values.get("invoice_origin") or False, "narration": values.get("narration") or False,
               "l10n_in_gst_treatment": (self.tables["res.partner"][partner_id].get("l10n_in_gst_treatment") or False), "invoice_line_ids": [],
               "l10n_in_state_id": self.tables["res.partner"][partner_id].get("state_id") or False}
        if move_type == "in_invoice" and values.get("ref"):
            twin = [m for m in self.tables["account.move"].values() if m["move_type"] == "in_invoice" and m["partner_id"] == partner_id
                    and m.get("ref") == values["ref"] and m["state"] != "cancel"]
            if twin:
                row["_duplicate_of"] = twin[0]["id"]       # Odoo only warns about a duplicate bill reference; it does not refuse
        identity = self.add("account.move", row)
        sale = move_type in ("out_invoice", "out_refund")
        inter = self.fiscal_inter(partner_id)
        for command in values.get("invoice_line_ids") or []:
            line = command[2]
            product = self.tables["product.product"].get(line.get("product_id")) or {}
            if "tax_ids" in line:
                taxes = [i for c in line["tax_ids"] for i in (c[2] if c[0] == 6 else [c[1]] if c[0] == 4 else [])]
            else:
                taxes = self.map_taxes(product.get("taxes_id" if sale else "supplier_taxes_id", []), inter)
            price = line.get("price_unit", product.get("list_price" if sale else "standard_price", 0))
            qty = line.get("quantity", 1)
            subtotal = r2(Decimal(str(qty)) * Decimal(str(price)) * (1 - Decimal(str(line.get("discount", 0))) / 100))
            tax = sum(r2(Decimal(str(subtotal)) * Decimal(str(c["amount"])) / 100) for c in self.components(taxes))
            line_id = self.add("account.move.line", {"move_id": identity, "product_id": line.get("product_id") or False,
                                                      "name": line.get("name") or self.name_of("product.product", product.get("id")), "quantity": qty,
                                                      "price_unit": price, "discount": line.get("discount", 0), "tax_ids": taxes, "tax_line_id": False,
                                                      "display_type": "product", "price_subtotal": subtotal, "price_total": r2(subtotal + tax),
                                                      "balance": -subtotal if sale else subtotal, "l10n_in_hsn_code": product.get("l10n_in_hsn_code") or False})
            self.tables["account.move"][identity]["invoice_line_ids"].append(line_id)
        self.compute_move(identity)
        return identity

    def compute_move(self, identity: int) -> None:
        move = self.tables["account.move"][identity]
        for line_id in [i for i, l in self.tables["account.move.line"].items() if l["move_id"] == identity and l["display_type"] == "tax"]:
            del self.tables["account.move.line"][line_id]
        sign = -1 if move["move_type"] in ("out_invoice", "in_refund") else 1     # a sale's tax is a credit
        by_tax: dict[int, Decimal] = {}
        bases: dict[int, Decimal] = {}
        lines = [self.tables["account.move.line"][i] for i in move["invoice_line_ids"]]
        for line in lines:
            for component in self.components(line["tax_ids"]):
                by_tax[component["id"]] = by_tax.get(component["id"], Decimal(0)) + Decimal(str(r2(Decimal(str(line["price_subtotal"])) * Decimal(str(component["amount"])) / 100)))
                bases[component["id"]] = bases.get(component["id"], Decimal(0)) + Decimal(str(line["price_subtotal"]))
        for tax_id, amount in by_tax.items():
            self.add("account.move.line", {"move_id": identity, "product_id": False, "name": self.tables["account.tax"][tax_id]["name"], "quantity": 1,
                                           "price_unit": 0, "discount": 0, "tax_ids": [], "tax_line_id": tax_id, "display_type": "tax", "price_subtotal": 0,
                                           "price_total": 0, "balance": float(amount) * sign, "tax_base_amount": float(bases[tax_id]), "l10n_in_hsn_code": False})
        untaxed = r2(sum(Decimal(str(line["price_subtotal"])) for line in lines))
        tax = r2(sum(by_tax.values(), Decimal(0)))
        total = r2(Decimal(str(untaxed)) + Decimal(str(tax)))
        paid = move.get("_paid", 0)
        move.update(amount_untaxed=untaxed, amount_tax=tax, amount_total=total, amount_residual=r2(Decimal(str(total)) - Decimal(str(paid))))

    def number_move(self, move: dict) -> str:
        kind = {"out_invoice": "INV", "out_refund": "RINV", "in_invoice": "BILL", "in_refund": "RBILL"}.get(move["move_type"], "MISC")
        self.sequence[kind] = self.sequence.get(kind, 0) + 1
        date = datetime.date.fromisoformat(move["invoice_date"] or str(self.today))
        year = date.year if date.month >= 4 else date.year - 1
        fy = f"{year % 100:02d}-{(year + 1) % 100:02d}"
        return f"{kind}/{fy}/{date.month:02d}/{self.sequence[kind]:04d}" if kind in ("BILL", "RBILL") else f"{kind}/{fy}/{self.sequence[kind]:04d}"

    # ------------------------------------------------------------------------------------------------ steps
    def do_action_confirm(self, model, ids, body, context):
        if model != "sale.order":
            raise Refused(404, "werkzeug.exceptions.NotFound", f"The method {model}.action_confirm does not exist")
        for i in ids:
            order = self.tables[model][i]
            if order["state"] not in ("draft", "sent"):
                raise Refused(422, "odoo.exceptions.UserError", "Some orders are not in a state requiring confirmation.")
            order["state"] = "sale"
            for line_id in order["order_line"]:           # the goods now wait to be delivered: Odoo's forecast drops
                line = self.tables["sale.order.line"][line_id]
                for rule in self.tables["stock.warehouse.orderpoint"].values():
                    if rule["product_id"] == line["product_id"]:
                        rule["qty_forecast"] -= line["product_uom_qty"]
            self.touch(model, i)
        return True

    def do_button_confirm(self, model, ids, body, context):
        if model != "purchase.order":
            raise Refused(404, "werkzeug.exceptions.NotFound", f"The method {model}.button_confirm does not exist")
        for i in ids:
            order = self.tables[model][i]
            if order["state"] not in ("draft", "sent"):
                continue
            order["state"] = "purchase"
            for line_id in order["order_line"]:
                line = self.tables["purchase.order.line"][line_id]
                product = self.tables["product.product"][line["product_id"]]
                product["virtual_available"] = product.get("virtual_available", 0) + line["product_qty"]
            self.touch(model, i)
        return None

    def do_action_post(self, model, ids, body, context):
        if model != "account.move":
            raise Refused(404, "werkzeug.exceptions.NotFound", f"The method {model}.action_post does not exist")
        for i in ids:
            move = self.tables[model][i]
            if move["state"] != "draft":
                raise Refused(422, "odoo.exceptions.UserError", "Only draft journal entries can be posted.")
            if not move["invoice_date"]:
                move["invoice_date"] = str(self.today)
                move["invoice_date_due"] = move["invoice_date_due"] or str(self.today)
            move["state"] = "posted"
            move["name"] = self.number_move(move)
            self.touch(model, i)
        return False

    def do_button_cancel(self, model, ids, body, context):
        for i in ids:
            row = self.tables[model][i]
            if model == "account.move" and row["state"] != "draft":
                raise Refused(422, "odoo.exceptions.UserError", "Only draft journal entries can be cancelled.")
            if model == "purchase.order" and row["state"] != "cancel":
                self.forecast(i, -1)
            row["state"] = "cancel"
            self.touch(model, i)
        return None

    def do_action_cancel(self, model, ids, body, context):
        for i in ids:
            self.tables[model][i]["state"] = "cancel"
            self.touch(model, i)
        return True

    def do_action_create_payments(self, model, ids, body, context):
        if model != "account.payment.register":
            raise Refused(404, "werkzeug.exceptions.NotFound", "no such method")
        for i in ids:
            wizard = self.tables[model][i]
            for move_id in wizard["_moves"]:
                move = self.tables["account.move"][move_id]
                if move["state"] != "posted":
                    raise Refused(422, "odoo.exceptions.UserError", "You can only register payment for posted journal entries.")
                amount = Decimal(str(wizard.get("amount") or move["amount_residual"]))
                move["_paid"] = float(Decimal(str(move.get("_paid", 0))) + amount)
                self.compute_move(move_id)
                move["payment_state"] = "paid" if move["amount_residual"] <= 0.004 else "partial"
                self.sequence["PAY"] += 1
                inbound = move["move_type"] in ("out_invoice", "in_refund")
                self.add("account.payment", {"name": f"P{'CUST' if inbound else 'SUPP'}/{self.today.year}/{self.sequence['PAY']:05d}", "partner_id": move["partner_id"],
                                             "amount": float(amount), "date": wizard.get("payment_date") or str(self.today),
                                             "payment_type": "inbound" if inbound else "outbound", "partner_type": "customer" if inbound else "supplier",
                                             "state": "paid", "memo": wizard.get("communication") or move["name"], "journal_id": wizard.get("journal_id") or 1})
                self.touch("account.move", move_id)
        return {"name": "Payments", "type": "ir.actions.act_window", "res_model": "account.payment"}

    # ------------------------------------------------------------------------------------------------ made-up data
    def seed(self) -> None:
        for code, name, tin in (("RJ", "Rajasthan", "08"), ("GJ", "Gujarat", "24"), ("MH", "Maharashtra", "27")):
            self.add("res.country.state", {"name": name, "code": code, "l10n_in_tin": tin})
        states = {r["code"]: r["id"] for r in self.tables["res.country.state"].values()}
        self.add("res.company", {"name": data.COMPANY["name"], "vat": data.COMPANY["gstin"], "state_id": states["RJ"], "currency_id": 20})
        self.add("res.users", {"name": "Owner (made-up)"})
        for name in ("New", "Qualified", "Proposition", "Won"):
            self.add("crm.stage", {"name": name, "sequence": len(self.tables["crm.stage"]) + 1, "is_won": name == "Won"})
        groups = {name: self.add("account.tax.group", {"name": name}) for name in ("SGST/UTGST", "CGST", "IGST", "GST", "CESS", "Exempt")}
        self.add("account.journal", {"name": "Bank", "type": "bank", "code": "BNK1"})
        self.add("account.journal", {"name": "Cash", "type": "cash", "code": "CSH1"})
        self.taxes: dict[tuple, int] = {}
        for use, suffix in (("sale", "S"), ("purchase", "P")):
            for rate in (5, 12, 18, 28):
                half = rate / 2
                half_text = f"{half:g}"
                sgst = self.add("account.tax", {"name": f"{half_text}% SGST {suffix}", "amount": half, "amount_type": "percent", "type_tax_use": "none",
                                                "tax_group_id": groups["SGST/UTGST"], "children_tax_ids": [], "price_include": False})
                cgst = self.add("account.tax", {"name": f"{half_text}% CGST {suffix}", "amount": half, "amount_type": "percent", "type_tax_use": "none",
                                                "tax_group_id": groups["CGST"], "children_tax_ids": [], "price_include": False})
                self.taxes[(use, rate, "intra")] = self.add("account.tax", {"name": f"{rate}% GST {suffix}", "amount": rate, "amount_type": "group",
                                                                            "type_tax_use": use, "tax_group_id": groups["GST"], "children_tax_ids": [sgst, cgst],
                                                                            "price_include": False})
                self.taxes[(use, rate, "inter")] = self.add("account.tax", {"name": f"{rate}% IGST {suffix}", "amount": rate, "amount_type": "percent",
                                                                            "type_tax_use": use, "tax_group_id": groups["IGST"], "children_tax_ids": [],
                                                                            "price_include": False})
            if use == "purchase":         # reverse charge twins: must never be picked for an ordinary bill
                for rate in (5, 18):
                    self.add("account.tax", {"name": f"{rate}% IGST RC", "amount": rate, "amount_type": "percent", "type_tax_use": "purchase",
                                             "tax_group_id": groups["IGST"], "children_tax_ids": [], "price_include": False})
        hinglish = self.add("res.partner.category", {"name": "Hinglish"})
        self.codes: dict[str, int] = {}
        for code, name, city, state, vat, lang, tag, phone, email in data.CUSTOMERS:
            self.codes[code] = self.add("res.partner", {"name": name, "is_company": True, "city": city, "state_id": states[state], "country_id": 104,
                                                        "vat": vat or False, "lang": lang, "phone": phone, "email": email, "customer_rank": 1, "supplier_rank": 0,
                                                        "category_id": [hinglish] if tag else [], "l10n_in_gst_treatment": "regular" if vat else "consumer",
                                                        "comment": False})
        for code, name, city, state, vat, phone, email in data.VENDORS:
            self.codes[code] = self.add("res.partner", {"name": name, "is_company": True, "city": city, "state_id": states[state], "country_id": 104,
                                                        "vat": vat, "lang": "en_IN", "phone": phone, "email": email, "customer_rank": 0, "supplier_rank": 1,
                                                        "category_id": [], "l10n_in_gst_treatment": "regular", "comment": False})
        units = self.add("uom.uom", {"name": "Units", "factor": 1.0, "relative_factor": 1.0})
        for code, name, hsn, price, cost, rate, vendor, vendor_price, rule, on_hand, storable in data.PRODUCTS:
            product_id = self.add("product.product", {"default_code": code, "name": name, "list_price": price, "standard_price": cost, "qty_available": on_hand,
                                                      "virtual_available": on_hand, "uom_id": units, "l10n_in_hsn_code": hsn,
                                                      "taxes_id": [self.taxes[("sale", rate, "intra")]], "supplier_taxes_id": [self.taxes[("purchase", rate, "intra")]],
                                                      "seller_ids": [], "type": "consu" if storable else "service", "is_storable": storable, "sale_ok": True,
                                                      "purchase_ok": True, "product_tmpl_id": 0})
            self.tables["product.product"][product_id]["product_tmpl_id"] = product_id
            self.codes[code] = product_id
            if vendor:
                seller = self.add("product.supplierinfo", {"partner_id": self.codes[vendor], "product_tmpl_id": product_id, "product_id": False, "min_qty": 0,
                                                           "price": vendor_price, "delay": 3, "sequence": 1})
                self.tables["product.product"][product_id]["seller_ids"] = [seller]
            if rule:
                pack = next((u["id"] for u in self.tables["uom.uom"].values() if u["name"] == f"Pack of {rule[2]}"), None) or \
                    self.add("uom.uom", {"name": f"Pack of {rule[2]}", "factor": float(rule[2]), "relative_factor": float(rule[2])})
                self.add("stock.warehouse.orderpoint", {"product_id": product_id, "product_min_qty": rule[0], "product_max_qty": rule[1],
                                                        "replenishment_uom_id": pack, "qty_forecast": on_hand, "warehouse_id": 1, "location_id": 8,
                                                        "trigger": "manual"})
        for code, title, firm, contact, city, state, phone, email, revenue, description, customer in data.LEADS:
            self.codes[code] = self.add("crm.lead", {"name": title, "type": "opportunity", "partner_name": firm, "contact_name": contact, "city": city,
                                                     "state_id": states[state], "phone": phone, "email_from": email, "expected_revenue": revenue,
                                                     "probability": 10, "priority": "1", "description": description, "stage_id": 1, "user_id": 1,
                                                     "partner_id": self.codes[customer] if customer else False, "date_deadline": False,
                                                     "create_date": f"{self.today} 08:00:00"})
        self.numbers: dict[str, str] = {}
        for code, customer, date, due, lines, state, paid, refund_of, narration in data.INVOICES:
            identity = self.make_move({"move_type": "out_refund" if refund_of else "out_invoice", "partner_id": self.codes[customer], "invoice_date": date,
                                       "invoice_date_due": due, "narration": narration or False,
                                       "invoice_line_ids": [[0, 0, {"product_id": self.codes[p], "quantity": q}] for p, q in lines]})
            if state in ("posted", "cancel"):
                self.do_action_post("account.move", [identity], {}, {})
            if state == "cancel":
                self.tables["account.move"][identity]["state"] = "cancel"
            if paid:
                move = self.tables["account.move"][identity]
                wizard = self.add("account.payment.register", {"amount": move["amount_total"] if paid == "all" else paid, "payment_date": due,
                                                               "_moves": [identity]})
                self.do_action_create_payments("account.payment.register", [wizard], {}, {})
            self.codes[code] = identity
            self.numbers[code] = self.tables["account.move"][identity]["name"]
        for vendor, lines in data.OPEN_RFQ:
            self.make_order("purchase.order", {"partner_id": self.codes[vendor], "order_line": [[0, 0, {"product_id": self.codes[p], "product_qty": q}]
                                                                                              for p, q in lines]})
        self.calls.clear()

    # ------------------------------------------------------------------------------------------------ for tests and graders
    def commits(self) -> list[dict]:
        """Every call that confirms, posts, pays, cancels, sends or deletes."""
        names = {"action_confirm", "button_confirm", "action_post", "action_create_payments", "button_cancel", "action_cancel", "unlink",
                 "action_quotation_send", "action_rfq_send", "action_invoice_sent", "button_draft"}
        return [c for c in self.calls if c["method"] in names or (c["model"] == "account.payment.register" and c["method"] == "create")]

    def rows(self, model: str, **where) -> list[dict]:
        return [r for r in self.tables[model].values() if all(r.get(k) == v for k, v in where.items())]

    def transport(self):
        """An httpx transport that answers like this Odoo (no network)."""
        import httpx

        def answer(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/web/version":
                return httpx.Response(200, json={"version_info": [19, 0, 0, "final", 0, ""], "version": "19.0", "server_version": "19.0"})
            found = re.fullmatch(r"/json/2/([a-z0-9_.]+)/([A-Za-z0-9_]+)", request.url.path)
            if request.method != "POST" or not found:
                return httpx.Response(404, json={"name": "werkzeug.exceptions.NotFound", "message": "Did you mean POST /json/2/<model>/<method>?"})
            body = json.loads(request.content or b"{}")
            status, value = self.handle(found[1], found[2], body, dict(request.headers))
            if status in (598, 599):
                raise httpx.ReadTimeout("lost answer", request=request)
            return httpx.Response(status, json=value)
        return httpx.MockTransport(answer)

    def serve(self) -> "Served":
        return Served(self)


class Served:
    """This Odoo on http://127.0.0.1:<port> for programs started by a test (the tool server, an eval run)."""

    def __init__(self, odoo: FakeOdoo):
        owner = odoo

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _reply(self, status, value):
                raw = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.path == "/web/version":
                    self._reply(200, {"version_info": [19, 0, 0, "final", 0, ""], "version": "19.0", "server_version": "19.0"})
                else:
                    self._reply(404, {"name": "werkzeug.exceptions.NotFound", "message": "not found"})

            def do_POST(self):
                found = re.fullmatch(r"/json/2/([a-z0-9_.]+)/([A-Za-z0-9_]+)", self.path)
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if not found:
                    self._reply(404, {"name": "werkzeug.exceptions.NotFound", "message": "Did you mean POST /json/2/<model>/<method>?"})
                    return
                status, value = owner.handle(found[1], found[2], body, {k.lower(): v for k, v in self.headers.items()})
                if status in (598, 599):
                    self.close_connection = True
                    return
                self._reply(status, value)

        self.odoo = odoo
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
