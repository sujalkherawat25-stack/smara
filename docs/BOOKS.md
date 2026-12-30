# Smara's business book (Desktop)

Smara keeps a small business's sales, purchase, stock, production and GST work in its own book on the PC, so a shop, trader,
distributor or small maker does not need Odoo, Tally or another ERP for the day-to-day work. The book is kept by two ready-made
employees on the Hire page:

- **Isha, Stock, purchase and production**: reorder drafts per supplier, goods received, supplier bills checked against the
  order and the goods, batches and expiry, production from recipes, stock counts.
- **Yash, Billing and GST**: GST invoices, delivery challans, credit notes, payments, reminder drafts, and every month the
  GSTR-1 upload file, the GSTR-3B working and the Tally import file.

Nothing in it is copied from Odoo (Odoo Community is LGPL-3). The workflows below are the same ones Odoo's apps run, written
again for how Indian small businesses work. Owners who already run Odoo can still connect it instead (docs/ODOO.md).

## Odoo's apps, what Indian businesses use today, and the book

| Odoo app | What Indian small businesses mostly use | In the book |
|---|---|---|
| Sales (quotation → order) | WhatsApp messages, a notebook, Vyapar or myBillBook | Sales order draft from the customer's message (`books_order`, the same message twice is one draft), confirmed on the owner's card |
| Inventory: delivery | Hand-written challan, Tally delivery note | Delivery challan against the order, numbered, PDF; batches with the earliest expiry go first; e-way bill flag over Rs 50,000 |
| Invoicing / Accounting: customer invoice | Tally, Busy, Marg (pharma), Vyapar, Excel | GST invoice: CGST + SGST or IGST from the two states, HSN digits by turnover, rounded to the rupee, numbered in one series a year, PDF with bank details; e-invoice flag above Rs 5 crore AATO |
| Point of sale: counter sale | Cash memo book, Tally cash sale | An invoice to "cash" is paid at the counter when issued: never in dues or reminders; one Sales voucher to the Cash ledger in Tally |
| Credit note | Tally credit note | Against the invoice, with or without the goods coming back; never more than the invoice |
| Purchase: reorder rules (min/max) | The owner's memory, an Excel sheet | Reorder level, reorder quantity and pack size per item; one draft purchase order per supplier, counting what is already on order |
| Purchase: receipt | Supplier's challan filed in a box | Goods received against the order, short or extra quantities noted, batch and expiry for items kept by batch, average cost |
| Purchase: vendor bill, 3-way match | Tally purchase entry, rarely checked | The supplier's bill checked against the order (rate, items) and the goods received (quantity), and against the bill's own total |
| Accounting: payment terms | Credit days in someone's head | Customer credit days; a micro or small supplier's bill is due within the MSMED Act's 45 days (15 with no written agreement) |
| Accounting: follow-ups | Phone calls, WhatsApp | Reminder drafts for overdue customers in their language (English or Hindi) with an Excel list; nothing is sent |
| Manufacturing: bill of materials, production order | Excel, the owner's notes | Recipe per item; a production run refuses with what is short, then takes the parts out and costs the finished item |
| Inventory: lots and expiry | Marg in pharmacies, nothing elsewhere | Batch and expiry per item that needs it; expired batches never go out; the morning check lists what expires within 30 days |
| Inventory: physical count | Yearly count, adjustment in Tally | Stock count or write-off with a reason, on the owner's card |
| India localization: GSTR-1 | The CA's office, the GST offline tool | The portal's "Prepare offline" JSON for the month: B2B, B2C large and small, credit notes, nil-rated, HSN summary (B2B and B2C), documents issued with cancelled numbers |
| India localization: GSTR-3B | The CA's office | The month's working: outward tax, inter-state sales to unregistered buyers, input tax from bills of registered suppliers, set-off in the Rule 88A order (IGST credit first, and what is left of it on CGST and SGST before any cash) |
| India localization: e-invoice | The IRP portal or a GSP | IRP JSON (schema 1.1) for B2B invoices and credit notes; the IRN is saved back on the invoice |
| Accounting export | Tally is the CA's book | Tally import XML for the month's invoices, credit notes, bills and payments; every voucher balances; ledger names can be the owner's own |

Not in the book yet: payroll (the new Labour Codes make it a job for its own employee, Neha), helpdesk, projects, point of sale,
bank feeds and e-way bills on the portal.

## Who keeps which side

Two employees from the Hire page keep the book, each on their own side, enforced by the book itself, so one sale or purchase is
never entered twice:

- **Isha (stock, purchase and production):** purchase orders, goods received, supplier bills, production runs, stock counts,
  reorder drafts.
- **Yash (billing and GST):** sales orders, delivery challans, invoices, credit notes, payments, reminders, GST and Tally files.

An issued invoice takes its own goods out of stock. An invoice made while the same customer's sales order for those goods is
still open warns on its card, so the goods do not leave stock twice.

## What runs by itself and what asks the owner

| Runs without a card | Always asks the owner on a card |
|---|---|
| Reading the book, the morning check, drafts (orders, invoices, purchase orders, credit notes), reorder and reminder drafts, reports and files (GSTR-1, GSTR-3B, Tally, e-invoice JSON, stock, ageing, statements) | Saving the business's details |
| Recording what happened: goods received, a supplier's bill (always with its own lines or total, never copied from our order), a delivery challan, a production run | Issuing an invoice or credit note; confirming a sales or purchase order |
| Adding items, parties and recipes, and reading them from the owner's Tally, Busy or Excel export | Recording a payment |
| Learning a routine from a job done once in a chat | Changing stock by hand, changing an item's GST rate or HSN, cancelling, approving a routine |

The card is made from the book, not from the model's words: the party, every line, the GST and the total as they will be issued.
If anything changed between the card and the yes (a GST rate, the party's state), the step refuses and the draft is made again.
Nothing is sent, filed or paid by Smara: the owner sends the PDFs, uploads the GST files and pays.

## Routines

When the owner asks Smara for a daily or weekly check of the book ("every morning at 9 check stock"), the book keeper does the
check once and saves it as a routine of the book, so it runs in code from then on rather than as a model job each day.
An employee who did a job once in a chat (the morning check, reorder drafts, reminder drafts, the month's GST files) can make it
a routine with `books_routine_learn`. The owner approves its card once; then it runs in code on the PC at the time set, with no
model and no chat, and sends a short report to the owner's phone. A routine can only read, draft and make files: issuing,
payments, stock or rate changes and cancelling are never a routine step.

## Where things are

- The book: `books/books.sqlite3` in Smara's own folder on the PC (not in the project folder).
- Files: in the project folder, under `Invoices/`, `Purchase orders/`, `Delivery challans/`, `GST/`, `Tally/`, `Stock/`, `Dues/`
  and `Statements/`. A file is never written over: a second one gets a new name.
- Rules checked on 30 Dec 2026 (GST rates after 22 Sep 2025, e-invoice limits, HSN digits, MSMED Act s.15, Tally's import format);
  they live in `src/smara/books_core.py`.

The Tally import file has not yet been tried on a real TallyPrime: import it into a copy of the company first.
