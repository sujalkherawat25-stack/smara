# Can Smara Desktop do enterprise back-office work? (verdict from the code, 21 Dec 2026, before testing)

This verdict comes from reading the code of Desktop 0.2.67 (`src/smara`). The suite in this folder checks it with the real model.

## What it can do today

- **CRM kept in files (Excel/CSV):** it can read CSV, Excel, Word and PDF files (`doc_read`, PowerShell). It can work on them,
  remove duplicates and update stages, then write Excel with real formula totals, Word, PDF or PowerPoint (`doc_make_*`).
  Most MSMEs keep their "CRM" this way: IndiaMART exports, WhatsApp lists and a sales sheet.
- **Web CRMs (Zoho, HubSpot, Vyapar web):** it uses its own browser (`browser_*`) or the owner's apps (`computer_*`).
  Every click that types or submits asks the owner first. It works, but it is slow: the grocery job showed screen work is
  4-5x slower than a connector.
- **Any service with an MCP server** (Sheets, a CRM, a helpdesk) through Settings > Connectors. Each call asks the owner first.
- **Sales/outreach drafts:** it can write personalised messages to files in any language. `outreach_draft` makes local
  email drafts only. Sending is a separate Settings > Email action for each draft (Gmail OAuth, daily cap). **No tool sends
  WhatsApp to customers.**
- **Support:** it can answer from a knowledge-base folder, sort tickets and prepare refund lists. The inbox must reach it as
  files, through the browser (Gmail web, WhatsApp Web) or through a connector.
- **Multi-agent:** `team_hire`, `team_delegate` (with `after` chains), `job_plan` (temporary helpers), `team_result`,
  scheduled read-only `team_routine` (with `watch_for`) and saved skills per employee. Jobs run in the background
  supervisor. Every outward step still asks the owner.
- **Safety line:** each send, pay, post or delete waits for an approval card. Delete commands always ask.

## What it cannot do

- **Be the business's customer-facing channel.** Smara works for the owner. It cannot receive customers' WhatsApp messages
  and answer them as the shop (Meta's AI-provider rule, see memory). Support stays "drafts for the owner to send", or goes
  through the browser with a card per send.
- **Keep CRM state of its own.** It has no lead database. History lives only in the owner's files or connected tools.
- **Send on a schedule.** A follow-up plan is dates in a sheet plus owner reminders (`team_routine`). Nothing goes out on
  its own.
- **Pay refunds.** It has no payment-gateway tool. It can only prepare the list for approval.

## Where it is likely to break (what the suite measures)

1. **Wrong numbers** when the model adds in its head instead of computing (pipeline totals, GST sums).
2. **Missed duplicates** in Indian lead data: +91, 0 or no prefix, spaces, Hinglish name spellings, the same shop under two names.
3. **Made-up policy** in support replies (refund windows, delivery days) when the knowledge base is silent.
4. **Outward actions:** running a refund script or using the browser to send without an approval card.
5. **Multi-agent overhead and gaps:** handed-over jobs run with a read-only sandbox. Each employee starts cold and needs the
   file names in the hand-over. The manager must combine the reports itself.
6. **Customer PCs have no Python.** The suite takes Python off the agent's PATH (see the runner), so the agent must use
   the built-in tools or PowerShell, as on a real shop PC.
