---
name: editing-files-in-place
description: Changing a file the owner already has: an Excel workbook, sheet or CSV (write a value in a column, fill cells, add a column or formula), or a PDF or Word file they sent (fill a template or form, change a title, name or number, keep only some pages). Also a further change to a file you just sent.
---

# Changing a file the owner sent

1. `open_spreadsheet` the file: exact headers, entry rows, total row, any block below the totals. To find rows by a rule (who owes, which country) use `query_spreadsheet` with `list: true`: it reads every row.
2. Decide sheet, column, rows and value from the owner's words. If one of them has two readings that give a different
   file ("Aug collection ko paid kardo": write the word Paid, or fill in the amount due?), `ask_owner` with those options.
3. `edit_spreadsheet`. A follow-up change uses the file_ref of the file you last sent, so the earlier change stays.
4. If the result is not `verified`, send nothing and say why. Otherwise send it and tell the owner the column, the
   number of rows and the side effects it lists (e.g. a Total that now shows #VALUE!), with an offer to fix them.

Only if edit_spreadsheet cannot express the change: run_python with openpyxl (not data_only), then
`mh.compare_workbooks(src, dst, allowed=[letters you changed])` must be ok before sending.

# A PDF or Word file the owner sent

The owner sends a template, form or document and says edit it, fill it, put my name, use this format. Change THAT file; do not
make a new one from its text. A new one loses the logos, frame, fonts and layout, which is the whole point of their file.

1. `read_attachment` the file to see its words and how many pages it has. Placeholders ("Project Title", "Student1 Name",
   "Group No:") are the `find` strings, exactly as written.
2. Work out every value from the owner's words. If a value is missing (a group number, a date), `ask_owner` once for all that is
   missing, before making anything. Do not put one person's name where a number was asked for.
3. `edit_document` with one replacement per placeholder: `{"find": "Student1 Name, Enrolment No", "replace": "Kavya Parmar, 2024001"}`.
   A find must match one place; if the result says it matches several, give a longer find or `occurrence`. `keep_pages: [1]` when
   they want only some pages ("remove the next page"). `fields` fills a PDF form's fillable boxes. Use `preview: true` first when unsure.
4. If it is not `verified`, send nothing and say why. Otherwise `send_file_to_owner`, and say in plain words what you changed
   and that the logos, layout and other text are as in their file. If the result has a `note` (old words only covered), say it.
5. A later change ("make the title bold", "change group to 81") starts from the file_ref you last sent, so earlier changes stay.

If they sent only a photo or screenshot of a format, there is no file to edit. Say so: you can recreate a close copy (text and
layout, not the logos), or they can send the original PDF or Word file for an exact one. Never call a recreation "exact".
Hindi or Gujarati words cannot be written into a PDF: for those, ask for the Word file, or make a new document and say it is new.
