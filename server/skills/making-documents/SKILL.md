---
name: making-documents
description: Making PDF and Word documents in any layout (reports, letters, invoices, certificates, flyers, timetables for school, study or shifts, statements), with their photos and logo, in the person's own saved format. Use whenever they ask for a PDF, Word file, timetable, letter or any document to send or print.
---

# Making documents that look professional

**Not for a file the owner sent.** If they attached a PDF or Word file and ask to edit, fill, correct or reuse it, load
`editing-files-in-place` and use `edit_document`: it keeps their logos and layout. `make_document` is for a document made from
scratch. If they send only a photo of a format, say you are recreating a close copy (not the original, no logos) and ask for the
original file when they want it exact.

## The tool
`make_document(kind, format, ...)` renders a print-quality A4 document (PDF default, or `docx` for a file the owner or CA will edit). It handles Hindi and Gujarati text correctly. Numbers for the built-in kinds come straight from the database, so you do not type them.

| kind | what it makes | needs |
|---|---|---|
| `statement` | A customer's account statement with ageing chart and UPI line | `party_id` |
| `reminder_letter` | A formal payment reminder letter with the overdue invoice table | `party_id`, `body` (the paragraph(s) only; greeting and sign-off are added) |
| `payables_schedule` | Supplier bills with 43B(h) deadlines | nothing |
| `owner_report` | Receivables, ageing, top overdue, collections, payables | `days` (optional) |
| `custom` | Anything else, from blocks you provide | `title`, `blocks` |

After it returns: read `figures`, confirm they match what the owner asked about, then `send_file_to_owner(file_ref)`. Send the file; do not paste its contents. If the owner wants a customer to receive it, tell them where it is and offer to draft the covering WhatsApp message for their approval. Files go to the owner only.

## Pick the layout: `style`
| style | for | what it does |
|---|---|---|
| `report` (default) | workings, reports, summaries | letterhead band, headline numbers, tables |
| `letter` | applications, notices, letters | letterhead, date on the right, `title` shown as the subject line; write the body as `letter` blocks |
| `invoice` | bills, quotations, receipts | big INVOICE title (use `title` for Quotation etc.), meta box (date, bill to, due), table with a strong total row |
| `certificate` | certificates, awards | landscape, framed, centred, serif; `subtitle` = "This certificate is presented to", a `heading` = the name, `signature` blocks sit side by side |
| `flyer` | offers, events, notices to put up | coloured title band, big centred text, photos |
| `timetable` | school, study, exam, shift or duty schedules | landscape, compact, made for one `timetable` block |
| `minimal` | plain black and white | no colours |

`look` changes the details: `accent` (#RRGGBB or a colour name), `font` (serif | sans), `landscape`, `page` (A4 | A5 | A3 | Letter),
`letterhead` (the name at the top), `line` (address or contact under it), `footer`, `border` (a frame), `logo` (the file_ref of a picture
they sent). Use their exact words for names and addresses.

## Their own format (remember how they like it)
- If they have a saved format, make_document uses it by itself (the result says `used_format`). `my_format: "none"` makes one plain.
- When they say they like a document's look, want "always like this", send a sample of their format (a PDF or photo of their letterhead,
  bill or certificate), or send a logo for their documents: `doc_format(action: "save", name, style, look, logo_ref | sample_ref,
  default: true)`. With `sample_ref` the colour, font, letterhead and logo are read from the sample; tell them what was taken in one
  line so they can correct it. The first saved format becomes the default.
- Offer to save a look at most once, after they liked a document. Never save one without their wish.
- To change only the colour or logo later, save again with the same name; `doc_format(action: "list")` shows what is saved.

## Timetables
One `timetable` block, `style: "timetable"`:
`{"type": "timetable", "corner": "Time", "columns": ["Mon", "Tue", ...], "rows": [["8:00-8:45", "Maths\nMr Rao", "English", ...], ...],
"legend": [["Lab", "Room 12"]]}`. A cell can have up to 3 lines (subject, teacher, room): the first is bold. Every subject keeps one
colour; a row that is the same in every column ("Lunch break") becomes one band; the same subject in back-to-back rows of a day
becomes one tall cell. A shift roster is the same grid: columns = days or dates, rows = people or shifts. A study plan: columns = days,
rows = time slots or weeks. Work out the slots first (start, period length, breaks) and check that each subject gets the hours asked
for before you make it; ask once if periods per day, days or breaks are missing. A long plan (a month) is one block per week with a
`heading` before each.

## Photos and logos
`{"type": "image", "file_ref": "<a photo from the chat>", "width": 60, "caption": "...", "align": "center"}` (width = % of the page
width). The logo goes in `look.logo` (or their saved format). Only pictures they sent or files you made can be used; a picture that
cannot be read is left out and named in `notes`.

## Custom documents: blocks
`blocks` is a list; each block has a `type`:
- `heading` {text}
- `paragraph` {text}
- `note` {text} (a shaded callout, for assumptions and caveats)
- `stats` {items: [{label, value, tone?: bad|good|warn, hint?}]} up to 4 across; `value` is already-formatted text
- `table` {columns: [{label, kind?: "money", align?}], rows: [[...]], total_row?: [...], caption?}. Give money columns as plain rupee numbers with `kind: "money"`; they are shown as Rs with Indian grouping. Dates as text like "05 Nov 2026".
- `bar_chart` {title, items: [{label, value}], money?: true}
- `keyvalues` {items: [[label, value]]}
- `bullets` / `numbered` {items: [...]}
- `letter` {text} (letter body, greeting and sign-off included) and `signature` {text: "Principal"}
- `image` and `timetable` (above), `page_break`, `spacer`

Limits: 60 blocks, 500 rows per table, 12 columns. Longer detail belongs in an Excel file.

## Their own PDF files (not made by you)
Joining PDFs or photos into one, splitting, removing, reordering or turning pages, adding blank pages, putting a logo, signature,
"PAID", a watermark or page numbers on pages: `pdf_tool` (see editing-files-in-place). Changing words in their file: `edit_document`.

## Quality rules (these are what separate good from sloppy)
1. **Verify first.** Compute with `run_python`, print the totals, and only then put them in the document. A total row must equal the sum of its rows.
2. **Lead with the answer.** A `stats` block of 2-4 headline numbers at the top, then the detail.
3. **One idea per section**, each with a short heading. No section for the sake of it.
4. **Say what the numbers are based on** in a `note`: the date, the data source, any assumption or estimate. Estimates are labelled as estimates.
5. **Plain language.** Write for the owner or their customer, not for an accountant. Keep customer-facing letters courteous and short.
6. **Names and invoice numbers exactly as in the ledger.** Do not translate or "correct" them.
7. **Language of the reader.** A letter to a Hindi- or Gujarati-speaking customer can be written in that language; the renderer handles the script.
8. **Right file for the request.** PDF means PDF; Word means `docx`; a spreadsheet the owner will sort or edit is an Excel file (`mh.write_xlsx`), not a PDF.
9. After sending, check the page count in the result is sensible (a one-customer statement should be one page; if it is 6, something is wrong).

## If it fails
The result has `error` and sometimes `detail`. A bad `party_id` means look the customer up again. A blocks error names the problem. Fix and retry once; if it still fails, tell the owner plainly rather than sending something else.
