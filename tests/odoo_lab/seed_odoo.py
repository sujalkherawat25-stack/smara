"""Fill a fresh local Odoo 19 database with the made-up data of tests/odoo_sample_data.py. Runs inside `odoo shell` (see README.md).

Never point this at a real Odoo: it renames the company and adds made-up customers, invoices and payments.
"""
import datetime
import sys

sys.path.insert(0, "/tmp/smara_seed")
import odoo_sample_data as data  # noqa: E402

env = env  # noqa: F821 - given by `odoo shell`
assert env.cr.dbname.startswith("smara_lab"), "seed only the local lab database"

india = env.ref("base.in")
states = {s.code: s for s in env["res.country.state"].search([("country_id", "=", india.id)])}
env["res.lang"]._activate_lang("hi_IN")
env["res.lang"]._activate_lang("en_IN")

company = env.company
company.write({"name": data.COMPANY["name"], "country_id": india.id, "state_id": states[data.COMPANY["state"]].id, "city": data.COMPANY["city"]})
if company.chart_template != "in":
    env["account.chart.template"].try_loading("in", company, install_demo=False)
# The GSTIN after the chart: a valid one marks the company GST-registered, which switches the GST taxes on. Set before the chart
# exists, the switch finds no taxes, and they stay off (a seed run twice hid this).
company.write({"vat": data.COMPANY["gstin"]})
assert company.l10n_in_is_gst_registered, "the made-up GSTIN was not accepted"

Tax = env["account.tax"].with_context(active_test=False)
if not Tax.search([("name", "=", "18% GST S"), ("company_id", "=", company.id)], limit=1).active:
    company.l10n_in_is_gst_registered = False
    company.l10n_in_is_gst_registered = True
assert Tax.search([("name", "=", "18% GST S"), ("company_id", "=", company.id)], limit=1).active, "GST taxes did not switch on"


def gst(rate, use):
    suffix = "S" if use == "sale" else "P"
    tax = Tax.search([("name", "=", f"{rate}% GST {suffix}"), ("company_id", "=", company.id)], limit=1)
    assert tax, f"{rate}% GST {suffix}"
    return tax


hinglish = env["res.partner.category"].search([("name", "=", "Hinglish")], limit=1) or env["res.partner.category"].create({"name": "Hinglish"})
partners = {}
for code, name, city, state, vat, lang, tag, phone, email in data.CUSTOMERS:
    partners[code] = env["res.partner"].create({
        "name": name, "is_company": True, "city": city, "state_id": states[state].id, "country_id": india.id, "vat": vat or False,
        "lang": lang, "phone": phone, "email": email, "customer_rank": 1, "category_id": [(6, 0, hinglish.ids if tag else [])],
        "l10n_in_gst_treatment": "regular" if vat else "consumer"})
for code, name, city, state, vat, phone, email in data.VENDORS:
    partners[code] = env["res.partner"].create({
        "name": name, "is_company": True, "city": city, "state_id": states[state].id, "country_id": india.id, "vat": vat,
        "phone": phone, "email": email, "supplier_rank": 1, "l10n_in_gst_treatment": "regular"})

warehouse = env["stock.warehouse"].search([("company_id", "=", company.id)], limit=1)
products = {}
for code, name, hsn, price, cost, rate, vendor, vendor_price, rule, on_hand, storable in data.PRODUCTS:
    template = env["product.template"].create({
        "name": name, "default_code": code, "list_price": price, "standard_price": cost, "l10n_in_hsn_code": hsn,
        "type": "consu" if storable else "service", "is_storable": storable, "taxes_id": [(6, 0, gst(rate, "sale").ids)],
        "supplier_taxes_id": [(6, 0, gst(rate, "purchase").ids)], "purchase_ok": True, "sale_ok": True})
    product = template.product_variant_id
    products[code] = product
    if vendor:
        env["product.supplierinfo"].create({"partner_id": partners[vendor].id, "product_tmpl_id": template.id, "price": vendor_price, "min_qty": 0})
    if rule:
        units = template.uom_id
        pack = env["uom.uom"].search([("name", "=", f"Pack of {rule[2]}"), ("relative_uom_id", "=", units.id)], limit=1) or \
            env["uom.uom"].create({"name": f"Pack of {rule[2]}", "relative_factor": rule[2], "relative_uom_id": units.id})
        if "uom_ids" in template._fields:
            template.uom_ids = [(4, pack.id)]
        env["stock.warehouse.orderpoint"].create({"product_id": product.id, "warehouse_id": warehouse.id, "location_id": warehouse.lot_stock_id.id,
                                                  "product_min_qty": rule[0], "product_max_qty": rule[1], "replenishment_uom_id": pack.id,
                                                  "trigger": "manual"})
    if storable and on_hand:
        env["stock.quant"].with_context(inventory_mode=True).create({
            "product_id": product.id, "location_id": warehouse.lot_stock_id.id, "inventory_quantity": on_hand}).action_apply_inventory()

new_stage = env["crm.stage"].search([], order="sequence", limit=1)
for code, title, firm, contact, city, state, phone, email, revenue, description, customer in data.LEADS:
    env["crm.lead"].create({"name": title, "type": "opportunity", "partner_name": firm, "contact_name": contact, "city": city,
                            "state_id": states[state].id, "phone": phone, "email_from": email, "expected_revenue": revenue,
                            "description": description, "stage_id": new_stage.id,
                            "partner_id": partners[customer].id if customer else False})

numbers = {}
Move = env["account.move"]
for code, customer, date, due, lines, state, paid, refund_of, narration in data.INVOICES:
    move = Move.create({
        "move_type": "out_refund" if refund_of else "out_invoice", "partner_id": partners[customer].id, "invoice_date": date,
        "invoice_date_due": due, "narration": narration or False,
        "invoice_line_ids": [(0, 0, {"product_id": products[p].id, "quantity": qty}) for p, qty in lines]})
    if state in ("posted", "cancel"):
        move.action_post()
    if state == "cancel":
        move.button_draft()
        move.button_cancel()
    if paid:
        amount = move.amount_total if paid == "all" else paid
        env["account.payment.register"].with_context(active_model="account.move", active_ids=move.ids).create({
            "amount": amount, "payment_date": due}).action_create_payments()
    numbers[code] = move.name

rfq = env["purchase.order"].create({"partner_id": partners["V04"].id, "order_line": [
    (0, 0, {"product_id": products[p].id, "product_qty": qty}) for p, qty in data.OPEN_RFQ[0][1]]})

env.cr.commit()
print("SEEDED", {"company": company.name, "partners": len(partners), "products": len(products), "invoices": numbers, "rfq": rfq.name})
