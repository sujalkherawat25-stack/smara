# Odoo in Smara Desktop

Smara works in the owner's own Odoo through Odoo's API. Odoo is never bundled with Smara or copied into it (Odoo Community is
LGPL-3); Smara only talks to it, like any other app the owner connects.

## Connecting

Settings > Connectors > **Connect Odoo**: the Odoo address (like `https://yourcompany.odoo.com`), the database name and an
API key (in Odoo: Preferences > Account Security > New API Key). Smara tries the key once, then keeps it with Windows' own
protection (DPAPI) in the PC's Smara folder. The key never appears in the chat, the logs or the activity log, and commands
cannot read that folder. Odoo keys last at most three months; Smara warns a week before the key's end date.

- Needs **Odoo 19 or later** (the JSON-2 API). Odoo Online allows API keys only on its Custom plan; Odoo.sh and self-hosted
  Odoo allow them on any plan.
- Uses CRM, Sales, Purchase, Inventory and Invoicing where installed; for GST, Odoo's India localization (`l10n_in`) with the
  company's GSTIN set.

## What Smara does by itself, and what always asks

| Runs without a card | Saves a draft (no card in Auto mode; asks in Ask mode; refused in Plan mode) | Always asks the owner on a card |
|---|---|---|
| Find and read leads, contacts, quotations, purchase orders, invoices, bills, payments, products and stock | Contact, lead (or a change to one), quotation from a lead, customer invoice, vendor bill from a supplier's PDF, purchase order, internal note | Confirm a quotation or purchase order, post an invoice or bill, record a payment, cancel one of Smara's own drafts, approve a routine |
| GST summary, dues and reorder list (worked out by code, saved as a file) and payment reminder drafts | | |

Nothing else: no deleting, no e-mail or e-invoice from Odoo, no messages to customers, no free-form access to Odoo's models.
A confirm, post or payment card shows the document's number, party and total, and Smara checks that Odoo still shows the same
before it acts. Every save carries a key in the record, so a retry, a lost answer or a second chat never makes a second record.
Text that others typed into Odoo (notes, descriptions) comes back marked as not to be trusted, and text that gives orders to
an AI is flagged so the owner hears about it. Neither is ever acted on.

## Routines

After a reorder, a round of payment reminders or a GST summary has run once, the owner can make it a routine ("every Monday
at 09:00"). It runs in code at that time, without the model, makes drafts only, and sends a short report to the phone. The
owner approves its card once; confirming, posting and payments are never part of a routine.

## Hiring

The Hire page has **Arjun, Odoo back office**: quotations from leads, vendor bills from PDFs, reorder drafts, payment
reminders and the GST summary. He uses the connected apps (Settings > Connectors) and has no browser or screen.

## Tests

- `tests/test_native_odoo.py`, `tests/test_odoo_routines.py`: against a made-up Odoo (`tests/fake_odoo.py`).
- `tests/test_odoo_lab_integration.py`: against a real Odoo Community 19 in Docker on this PC (`tests/odoo_lab/README.md`).
- `tests/evals/full_enterprise_Suite`: six Odoo scenarios with the real model (`odoo_*`), graded from what is in Odoo afterwards.
