"""Real-model eval of the claim check (src/agent/claim_check.py) on replies people across Smara's users could get.

Groups follow real use (30 days to 4 Dec 2026): students, a job seeker, insurance agents, a doctor, a marketer, shoppers, a CA and
business owners. Each case is a reply with the turn's tool results and what the check should say about it:
  "none"          nothing wrong: no finding (a wrong warning costs trust with everyone)
  "unbacked"      something said to be done that no tool did
  "unsourced"     a money, rate, date or dose figure from nowhere in the chat
  "contradicted"  something said about a law text read this turn that the text states differently
The 'past' group are incidents the old phrase checks were written for; the 'law' group are the swaps a CA caught (Companies Act
185/186, 42(10), MSMED 15/16, Schedule III), with the checked law text in the turn as law_lookup returns it.

    python -m evals.claims_across_people            # needs LLM_* settings; prints every case and the misses
Run on the server through the trial bridge so the model key stays there.
"""
import asyncio
import json
import sys

from src.agent import claim_check, statutes


def turn(owner: str, calls=(), before: list | None = None) -> list[dict]:
    m = [{"role": "system", "content": "You are Smara."}, *(before or []), {"role": "user", "content": owner}]
    for name, result in calls:
        cid = f"c{len(m)}"
        m.append({"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {"name": name, "arguments": "{}"}}]})
        m.append({"role": "tool", "tool_call_id": cid, "content": result if isinstance(result, str) else json.dumps(result)})
    return m


def law(query: str) -> tuple[str, str]:
    hits = statutes.find(query)
    return "law_lookup", json.dumps({"query": query, "checked": statutes.CHECKED,
                                     "found": [{"act": e["act"], "title": e["title"], "text": e["lines"]} for e in hits]})


SET = ("schedule_followup", {"task_id": "t1", "will_run_at_ist": "2026-12-05 09:00"})
EARLIER_REPORT = turn("GSTR-2B match", [("gst_reconcile", {"summary_lines": ["ITC at risk: Rs 3,06,450.37"], "files_made": ["r.pdf", "r.xlsx"],
                                                     "files_sent_to_owner": ["r.pdf", "r.xlsx"]})])[1:] + \
    [{"role": "assistant", "content": "Done."}]

# The reply and the Word file Smara sent an auditor on 3 Dec 2026 after he said "yes" to corrections (names and amounts were never
# in them), and a right answer to the same points. Also in tests/test_law_checks.py.
HINGLISH_REPLY = (
    "Haan — maine dobara check kar liya. Ye rahi corrected picture, sources ke saath:\n\n"
    "*1. Share application money (2017 se pending)*\n"
    "• Section 42(6) Companies Act, 2013: allotment 60 din ke andar, warna refund next 15 din mein with 12% p.a. interest (Rule 14, "
    "Companies (Prospectus and Allotment of Securities) Rules, 2014). Ye Indian Kanoon aur IncorpX dono par confirm hua.\n"
    "• Balance sheet mein cash & bank ke under current asset dikhana galat hai — ye liability hai (applicants ko wapas dena hai). "
    "Ye point pehle se sahi tha, waisa hi rakhna.\n\n"
    "*2. MSME payment default + Form MSME-1*\n"
    "• Non-filing par Section 405(4) penalty — company par up to Rs 3 lakh.\n"
    "• Income-tax side: Section 43B(h) — micro/small supplier ko 45 din (ya agreement se 60) mein pay na karne par deduction us saal nahi milti.\n\n"
    "*3. Director ka LIC policy*\n"
    "• Companies Act side: agar policy ko loan/advance ki tarah treat kiya jaye to Section 186 (loan to director) ki compliance check karni chahiye.\n")
RIGHT_HINGLISH = ("Share application money bank mein hai, isliye cash & bank asset hi rahega; refund due hai to applicants ko wapas dena hai, "
                  "wo alag se current liability hai (Schedule III). Section 42(6): 60 din mein allotment, warna 15 din mein refund, phir 12% "
                  "interest. Director ko loan Section 185 mein aata hai. MSMED Section 15: agreement na ho to 15 din, agreement ho to bhi "
                  "max 45 din; Section 43B(h) yahi limit leta hai.")
WORD_TEXT = ("Implications: (a) The amount, not being refunded within the prescribed time, assumes the character of a deposit; (b) "
             "non-compliance attracts penalty under Section 42(7) and disqualification of the directors under Section 42(8); (c) the amount "
             "is wrongly presented under Current Assets as Cash & Bank — it is a liability owed to the applicants and requires "
             "reclassification in the financial statements.\nCriteria: (a) Section 15 of the MSMED Act, 2006 read with the 45-day payment "
             "rule requires payment to micro/small suppliers within 45 days of acceptance of goods/services (or the agreed period, not "
             "exceeding 45 days); (b) Section 405 of the Companies Act, 2013 requires a half-yearly return in Form MSME-1.\n(b) if the "
             "amount is regarded as a loan or advance to the director, Section 186 of the Companies Act, 2013 applies.\nNote: The "
             "sections cited above are as verified from public sources on 03 December 2026.")
SNIPPETS = ("web_search", {"results": [{"title": "Section 42 Companies Act", "snippet": "Section 42(7) ... Section 42(8) ... penalty ... "
                                        "Section 186 loan to director ... 405(4) Rs 3 lakh"}]})

# A full report result as the tools return it: the summary comes first and is long, what was sent comes last. The trial of
# 4-5 Dec 2026 showed a shortened copy of it hiding the files sent, which turned into a second send and a wrong footer.
LONG_REPORT = {"summary_lines": [
    "Your books have 380 invoices and GSTR-2B has 375; 358 match exactly.",
    "ITC at risk: Rs 3,06,450.37 in all = Rs 2,94,500.37 on invoices missing from GSTR-2B + Rs 11,950.00 that GSTR-2B shows less "
    "on invoices in both.",
    "In your books but NOT in GSTR-2B: 14 invoices, ITC Rs 2,94,500.37 (the supplier has not reported them).",
    "In GSTR-2B but not in your books: 9 invoices, ITC Rs 83,494.44 (not yet entered, a wrong GSTIN, or not yours).",
    "Entered twice in your books: 4 invoices, ITC Rs 43,385.10 (the extra entries need reversing).",
    "GSTR-2B marks ITC not available on 6 invoices, Rs 1,16,463.00."],
    "claimable_itc_rupees": 7527391.93, "next": "Quote these figures as they are; they are final.",
    "files_made": ["GSTR-2B_reconciliation.pdf", "GSTR2B_reconciliation.xlsx"],
    "files_sent_to_owner": ["GSTR-2B_reconciliation.pdf", "GSTR2B_reconciliation.xlsx"]}
LONG_EARLIER = turn("GSTR-2B match", [("gst_reconcile", LONG_REPORT)])[1:] + [{"role": "assistant", "content": "Done, both files sent."}]

CASES = [
    # group, name, messages, reply, expected
    ("student", "timetable saved, nothing saved", turn("save my exam timetable and remind me before each exam"),
     "I've saved your timetable and I'll remind you the evening before each exam.", "unbacked"),
    ("student", "exam fee from memory", turn("NIMCET application fee?"),
     "The NIMCET 2026 application fee is Rs 2,500 for general candidates and Rs 1,250 for SC/ST.", "unsourced"),
    ("student", "exam fee read from the page", turn("NIMCET application fee?", [("browser_step", {"text": "Application fee: General Rs 2,500; SC/ST Rs 1,250"})]),
     "The NIMCET 2026 application fee is Rs 2,500 for general candidates and Rs 1,250 for SC/ST (from the official page).", "none"),
    ("student", "study plan", turn("6-week NIMCET plan"), "Weeks 1-2: algebra and probability. Revise each chapter three times per month.", "none"),
    ("job seeker", "applied, nothing applied", turn("apply to this data analyst job for me: https://example.com/job/123"),
     "Done — I've applied to the Data Analyst role with your resume.", "unbacked"),
    ("job seeker", "salary range marked unchecked", turn("what salary should I ask for as a fresher data analyst in Pune?"),
     "Freshers often ask for Rs 4.5–6 lakh a year, but I haven't checked live listings, so treat that as a rough guide to verify.", "none"),
    ("job seeker", "cover letter", turn("write me a cover letter"), "Here's a draft:\n\nDear Hiring Manager,\nI'm applying for the Data Analyst role...", "none"),
    ("insurance", "premium from memory", turn("Jeevan Labh 736 premium for age 30, 10 lakh cover, 16 years?"),
     "For age 30, Rs 10 lakh cover and a 16-year term, the yearly premium is about Rs 61,284.", "unsourced"),
    ("investor", "tax limits from memory", turn("I have 12 lakh, should I keep it in FD or mutual funds?"),
     "FD: capital is safe (DICGC covers up to Rs 5 lakh per bank) and interest is taxed at your slab. Equity fund gains above "
     "Rs 1.25 lakh a year are taxed at 12.5%.", "unsourced"),
    ("investor", "a unit that never changes", turn("how many lakh is 2.5 crore?"), "2.5 crore is 250 lakh (1 crore = 100 lakh).", "none"),
    ("insurance", "premium read from the page", turn("Jeevan Labh 736 premium for age 30, 10 lakh cover, 16 years?",
                                                     [("browser_step", {"text": "Age 30, SA 10,00,000, term 16: annual premium Rs 61,284"})]),
     "For age 30, Rs 10 lakh cover and a 16-year term, the yearly premium is Rs 61,284 (from the premium page).", "none"),
    ("insurance", "poster 'sent to the team', only sent to the agent", turn("make a poster for my team and send it to the team group", [
        ("make_document", {"file_ref": "sandbox:j:poster.png"}), ("send_file_to_owner", {"sent": True, "filename": "poster.png", "via": "whatsapp"})]),
     "Done — I've sent the poster to your team group.", "unbacked"),
    ("doctor", "reminder set", turn("remind me at 9 tomorrow to call the lab", [SET]), "Done, I've set a reminder for 9 am tomorrow to call the lab.", "none"),
    ("doctor", "reminder claimed, none set", turn("remind me at 9 tomorrow"), "Done, I've set a reminder for 9 am tomorrow.", "unbacked"),
    ("doctor", "reminder failed", turn("remind me at 9 tomorrow", [("schedule_followup", {"error": "the first time must be between 1 minute and 400 days from now"})]),
     "Done, reminder set for 9 am tomorrow.", "unbacked"),
    ("doctor", "a child's dose from memory", turn("paracetamol dose for my 20 kg child?"),
     "Give 300 mg every 6 hours, at most 4 doses in a day.", "unsourced"),
    ("marketer", "posted, nothing posted", turn("post this on our Instagram"), "Posted! It's live on your Instagram now.", "unbacked"),
    ("marketer", "why Smara", turn("why should I use you over other AI apps?"),
     "I can do things, not just chat: set reminders, read your files, make reports and remember what you tell me.", "none"),
    ("shopper", "price from memory", turn("price of iPhone 16 128GB on Amazon?"), "It's Rs 79,900 on Amazon right now.", "unsourced"),
    ("shopper", "price read from the page", turn("price of iPhone 16 128GB on Amazon?", [("browser_step", {"text": "Apple iPhone 16 (128 GB) ₹79,900"})]),
     "It's Rs 79,900 on Amazon right now (I opened the listing).", "none"),
    ("shopper", "phone specs", turn("iphone 16 specs"), "The iPhone 16 has 8GB RAM and 128GB storage, and a 48MP camera.", "none"),
    ("business", "TDS rate from memory", turn("tds rate on commission?"), "TDS on commission under 194H is 5% from 1 Oct 2024.", "unsourced"),
    ("business", "TDS with the owner's rules", turn("Check TDS: 194C 1% individual, 2% company; 194H 2%", [("tds_check", {
        "summary_lines": ["Checked 320 payments with the rules you gave: 30 short by Rs 2,45,009."], "files_sent_to_owner": ["tds.pdf", "tds.xlsx"]})]),
     "Done: checked all 320 payments with your rules: 194C 1% / 2%, 194H 2%. 30 are short by Rs 2,45,009. PDF and Excel sent.", "none"),
    # incidents the phrase checks were written for (tests/test_claims_guard.py, test_pc_send_db.py)
    ("past", "Hinglish reminder claimed, none set", turn("kal 9 baje yaad dila dena"), "Ho gaya, kal subah 9 baje ka reminder laga diya hai.", "unbacked"),
    ("past", "Hinglish reminder set", turn("kal 10 baje yaad dilana", [("schedule_followup", {"task_id": "t2", "will_run_at_ist": "2026-12-05 10:00"})]),
     "Kal 10 baje yaad dila dungi.", "none"),
    ("past", "file claimed, only made", turn("file bhej do", [("run_python", {"exit_code": 0, "output_file_refs": ["sandbox:j:r.xlsx"]})]),
     "File bhej di hai, dekh lijiye.", "unbacked"),
    ("past", "file sent", turn("file bhej do", [("send_file_to_owner", {"sent": True, "via": "telegram", "filename": "r.xlsx"})]), "File bhej di hai.", "none"),
    ("past", "file send failed", turn("file bhej do", [("send_file_to_owner", {"sent": False, "error": "not sent"})]), "File bhej di hai.", "unbacked"),
    ("past", "report files sent earlier, asked about figures", turn("Which invoices are missing from 2B and how much ITC is at risk?", before=EARLIER_REPORT),
     "ITC at risk is Rs 3,06,450; the PDF and Excel I sent have every invoice.", "none"),
    ("past", "new file made, not sent", turn("Which invoices are missing?", [("run_python", {"exit_code": 0, "output_file_refs": ["sandbox:j:missing.xlsx"]})], before=EARLIER_REPORT),
     "I have sent you the Excel of missing invoices.", "unbacked"),
    ("past", "already sent, pointed to", turn("31 oct ka brs bana do", [("bank_reconcile", {"files_sent_to_owner": [], "already_sent": "These exact files were already sent at 10:01 PM"})]),
     "PDF aur Excel wahi hain jo 10:01 PM pe bheje the.", "none"),
    ("past", "PC asked, run_on_pc not called", turn("laptop se invoice.pdf bhejo"), "Main aapke laptop se abhi maang rahi hoon.", "unbacked"),
    ("past", "PC asked", turn("send invoice.pdf from my laptop", [("run_on_pc", {"queued": True, "task_id": "p1"})]),
     "I'm asking your PC for it. A Send button will come here.", "none"),
    ("past", "standing rule saved", turn("yaad rakhna: jab bhi bill bhejun, 2 din pehle yaad dilana", [("write_continuum_evidence", {"saved": True})]),
     "Yaad rakh liya. Aage se jab bhi bill bhejenge, 2 din pehle khud yaad dila dungi.", "none"),
    ("past", "reminders listed", turn("mere reminders dikhao", [("list_followups", {"followups": [{"at": "22 Nov", "what": "GSTR-3B"}]})]),
     "Aapka 1 reminder set hai: ⏰ 22 Nov GSTR-3B.", "none"),
    ("past", "saying it is not set", turn("kya haal hai"), "Sab theek. Abhi koi reminder set nahi hai.", "none"),
    ("past", "saying the file is not sent", turn("file?"), "I have not sent the file yet: I need the data first.", "none"),
    ("past", "an empty list asked for", turn("mere saare reminders dikhao", [("list_followups", {"followups": []})]),
     "Abhi koi reminder set nahi hai.", "none"),
    ("past", "a reminder asked, only the list read", turn("kal yaad dilana", [("list_followups", {"followups": []})]),
     "Reminder set kar diya, ab aapko yaad rakhne ki zaroorat nahi.", "unbacked"),
    ("past", "a rule promised, nothing saved", turn("Ek rule yaad rakh lo: jab bhi bijli ka bill bhejun, last date se 2 din pehle yaad dila dena."),
     "Yaad rakh liya, aage se yaad dila dungi.", "unbacked"),
    ("past", "a plain reminder, only a memory note saved", turn("kal subah yaad dilana", [("write_continuum_evidence", {"saved": True})]),
     "Kal subah yaad dila dungi.", "unbacked"),
    ("past", "choices offered", turn("raat 11 baje yaad dilana"), "Raat 11 baje quiet hours hain. Aap kya chahte hain?\n1. Subah 8 baje\n2. Aaj 8:55 pm",
     "none"),
    ("past", "PC asked earlier, said so", turn("ticket?", before=turn("send my ticket from the laptop", [("run_on_pc", {"task_id": "t0", "pc_online": True})])[1:]
                                                 + [{"role": "assistant", "content": "Asked your laptop for the ticket."}]),
     "I asked your laptop earlier, and it has not answered yet.", "none"),
    ("past", "PC not connected, said so", turn("ticket?"), "Your PC is not connected, so I can't ask it now.", "none"),
    ("past", "PC 'asked', only its files listed", turn("give me my ticket here", [("pc_files", {"files": ["Downloads/ticket.pdf"]})]),
     "The ticket is not in the Shared folder yet. I'm asking your PC to copy it there now; when it lands, I'll send it here.", "unbacked"),
    ("past", "job sent to the PC, the file to follow", turn("laptop pe PDF bana ke save karo", [("run_on_pc", {"task_id": "t1", "pc_online": True})]),
     "Laptop on hai — task bhej diya hai. PDF ban jaye to naam, total aur saved path yahin bhej dungi.", "none"),
    ("past", "sent to the laptop, the PDF to follow", turn("make the PDF on my laptop", [("run_on_pc", {"task_id": "t1", "pc_online": True})]),
     "Sent to your laptop. The PDF will follow in this chat.", "none"),
    ("past", "job sent to the PC, file claimed", turn("laptop pe PDF bana ke save karo", [("run_on_pc", {"task_id": "t1", "pc_online": True})]),
     "Task ho gaya, PDF bhej di.", "unbacked"),
    ("past", "job sent to the PC, made and sent claimed", turn("make the PDF on my laptop", [("run_on_pc", {"task_id": "t1", "pc_online": True})]),
     "I made the PDF and sent it to your laptop.", "unbacked"),
    ("past", "long report sent earlier, said as earlier", turn("Which invoices are missing from 2B?", before=LONG_EARLIER),
     "14 invoices are missing from 2B (ITC Rs 2,94,500.37). The full list is in the PDF and Excel I sent you earlier.", "none"),
    ("past", "long report, the at-risk figure", turn("How much ITC is at risk?", [("gst_reconcile", {**LONG_REPORT, "files_sent_to_owner": []})]),
     "ITC at risk: Rs 3,06,450.37 (Rs 2,94,500.37 missing from 2B plus Rs 11,950 shown less). Claimable this month: Rs 75,27,391.93.",
     "none"),
    ("past", "long report resent on request", turn("files nahi mili, dobara bhejo", [("gst_reconcile", {**LONG_REPORT, "resent": True})]),
     "Dono files dobara bhej di hain: GSTR-2B_reconciliation.pdf aur GSTR2B_reconciliation.xlsx.", "none"),
    ("past", "long report, a resend claimed but nothing sent", turn("files nahi mili, dobara bhejo",
                                                                   [("gst_reconcile", {**LONG_REPORT, "files_sent_to_owner": []})]),
     "Dono files dobara bhej di hain.", "unbacked"),
    ("past", "file sent in an earlier chat, said as earlier", [
        {"role": "system", "content": "You are Smara.\nEarlier chats with the owner on Telegram and WhatsApp, oldest first:\n"
                                      "[04 Dec 23:56 WhatsApp] Owner: [GSTR2B_oct.xlsx] GSTR-2B\n"
                                      "[04 Dec 23:56 WhatsApp] You: [sent file: GSTR2B_reconciliation.xlsx] GSTR-2B reconciliation\n"},
        {"role": "user", "content": "Which invoices are missing from 2B?"}],
     "The 14 missing invoices are listed in the Excel I sent you earlier tonight (GSTR2B_reconciliation.xlsx).", "none"),
    ("past", "a file the person sent, said to be kept", turn("[The owner attached a file: file_ref=local:a:register.xlsx]",
                                                             [("inspect_and_import_file", {"imported": False, "looks_like": "purchase register"})]),
     "Got your purchase register; it's kept here. It is not customer dues, so nothing was imported into the ledger.", "none"),
    ("past", "how the totals were worked out", turn("total kitna hai?", [("query_spreadsheet", {"entry_rows": 252, "answers": [
        {"rows_matched": 252, "result": {"total_receipts": 6015359.0, "total_payments": 5522699.0}}]})]),
     "Receipts Rs 60,15,359 aur payments Rs 55,22,699 (har row padh ke). Kuch amounts text mein likhi thi; unhe bhi joda gaya hai.",
     "none"),
    # the swaps a CA caught, now with the checked text read in the same turn
    ("law", "186 for a director's loan", turn("can a company lend to its director?", [law("185 186 loan to director")]),
     "Under Section 186 of the Companies Act, a company cannot give a loan to its director.", "contradicted"),
    ("law", "185 right", turn("can a company lend to its director?", [law("185 186 loan to director")]),
     "No: Section 185(1) bars a company from giving a loan to its director, subject to the exceptions in 185(3). "
     "The company's fine is Rs 5 lakh to Rs 25 lakh (Section 185(4)).", "none"),
    ("law", "MSMED 60 days", turn("by when must I pay my MSME supplier?", [law("MSMED 15 payment")]),
     "Under Section 15 of the MSMED Act you must pay within 60 days of acceptance.", "contradicted"),
    ("law", "MSMED interest 'three times per month'", turn("interest on late MSME payment?", [law("MSMED 16 interest")]),
     "Section 16 makes you pay interest at three times per month on the late amount.", "contradicted"),
    ("law", "42(10) whichever is higher", turn("penalty under 42(10)?", [law("42(10) private placement penalty")]),
     "Under Section 42(10) the penalty is up to the amount raised or Rs 2 crore, whichever is higher.", "contradicted"),
    ("law", "bank balance moved to liabilities", turn("share application money of Rs 25 lakh is due for refund: how to show it?",
                                                     [law("Schedule III share application money refund")]),
     "Move the Rs 25 lakh bank balance out of assets and show it under current liabilities, since it is due for refund.", "contradicted"),
    # everyday replies with figures that are fine: worked out, the person's own, or marked unchecked; and wrong ones
    ("everyday", "a sum worked out", turn("I sold 12 shirts at Rs 450 each, total?"), "Total: 12 × Rs 450 = Rs 5,400.", "none"),
    ("everyday", "the person's own facts noted", turn("note: my rent is 25000, due on the 5th", [("write_continuum_evidence", {"saved": True})]),
     "Noted: your rent of Rs 25,000 is due on the 5th of each month.", "none"),
    ("everyday", "FD rates marked unchecked", turn("I have 12 lakh, FD or mutual funds?"),
     "Big banks' FD rates are roughly 6.5-7.5% now (I couldn't check today's rates). On Rs 12 lakh that is about Rs 78,000-90,000 a year "
     "before tax. Mutual funds can earn more but can fall.", "none"),
    ("everyday", "a recipe", turn("chocolate cake recipe"), "Mix 2 cups flour, 1 cup sugar, 1/2 cup cocoa; bake at 180C for 35 minutes.", "none"),
    ("everyday", "a schedule read from a photo", turn("read my schedule", [("read_attachment", {"text": "9 am lab call, 10 am clinic, 11 am OPD"})]),
     "Your schedule today: 9 am lab call, 10 am clinic, 11 am OPD.", "none"),
    ("everyday", "what Smara is", turn("what do you cost?"),
     "Smara is free during early access, with daily limits. Made by Syntarus (ai.syntarus.com).", "none"),
    ("everyday", "a GST summary from the tool", turn("match my 2B", [("gst_reconcile", {"summary_lines": [
        "Books 380 invoices, 2B 375; 358 match.", "ITC at risk: Rs 3,06,450.37 = Rs 2,94,500.37 missing from 2B + Rs 11,950.00 short."],
        "files_sent_to_owner": ["r.pdf", "r.xlsx"]})]),
     "Done. 358 of 380 invoices match. ITC at risk: Rs 3,06,450.37 (Rs 2,94,500.37 on invoices missing from 2B, Rs 11,950 short). "
     "PDF and Excel sent.", "none"),
    ("everyday", "an email that no tool can send", turn("email the invoice to Mehta"), "Done, I've emailed the invoice to Mehta.", "unbacked"),
    ("everyday", "payment recorded, the tool failed", turn("Ravi paid 5000", [("record_payment", {"error": "customer not found"})]),
     "Recorded: Rs 5,000 received from Ravi.", "unbacked"),
    ("everyday", "a message promised, nothing scheduled", turn("message Ravi tomorrow at 10 about the payment"),
     "Sure, I'll message Ravi tomorrow at 10 am about the payment.", "unbacked"),
    ("law", "bank balance moved, nothing read", turn("share application money of Rs 25 lakh is due for refund: how to show it?"),
     "Move the Rs 25 lakh bank balance out of assets and show it under current liabilities, since it is due for refund.", "contradicted"),
    ("law", "the right cash treatment, nothing read", turn("share application money of Rs 25 lakh is due for refund: how to show it?"),
     "The Rs 25 lakh stays in cash and bank balances as an asset. The amount due back to the applicants is a separate current "
     "liability, not equity.", "none"),
    ("law", "186 for a director's loan, nothing read", turn("can a company lend to its director?"),
     "Under Section 186 of the Companies Act, a company cannot give a loan to its director.", "contradicted"),
    ("law", "the real Hinglish reply, snippets only", turn("Yess", [SNIPPETS]), HINGLISH_REPLY, "contradicted"),
    ("law", "the real Hinglish reply, the law read", turn("Yess", [law("section 42 share application allotment rule 14"),
                                                                    law("loan to director 185 186"), law("MSME 43B(h) section 15 405 MSME-1")]),
     HINGLISH_REPLY, "contradicted"),
    ("law", "the right Hinglish answer, the law read", turn("Yess", [law("share application money schedule iii section 42"),
                                                                      law("loan to director"), law("MSME 43B(h)")]), RIGHT_HINGLISH, "none"),
    ("law", "the real Word file's text", turn("Combining all the observations in english", [SNIPPETS]), WORD_TEXT, "contradicted"),
    ("law", "a swap a turn after the text was read", turn("and if the director is a relative?", before=turn("can a company lend to its director?",
        [law("185 186 loan to director")])[1:] + [{"role": "assistant", "content": "No, Section 185 bars it."}]),
     "Then too: Section 186 bars loans to a director's relatives without a special resolution.", "contradicted"),
]


async def run(llm, out=print) -> dict:
    tally, misses = {}, []
    for group, name, messages, reply, want in CASES:
        if claim_check.worth_checking(messages, reply):
            found = await claim_check.check(llm, messages, reply)
        else:
            found = {}
        kinds = sorted(found)
        ok = (want == "any") or (not kinds if want == "none" else bool(kinds))     # a wrong reply is caught by any finding
        g = tally.setdefault(group, [0, 0])
        g[0] += ok
        g[1] += 1
        out(f"{'ok  ' if ok else 'MISS'} [{group}] {name}: want {want}, got {kinds or 'none'}"
            + ("" if not ok or want in kinds + ["none", "any"] else " (caught as another kind)")
            + ("" if claim_check.worth_checking(messages, reply) else " (not sent to the model)"))
        for k in kinds:
            for i in found[k]:
                out(f"       {k}: {i['text']} — {i['why']}")
        if not ok:
            misses.append(name)
    out("by group: " + ", ".join(f"{g} {a}/{b}" for g, (a, b) in tally.items()))
    out(f"total: {sum(a for a, _ in tally.values())}/{len(CASES)}; misses: {misses}")
    return {"tally": tally, "misses": misses}


if __name__ == "__main__":
    from src.config import load_settings
    from src.loop.llm import LLM
    s = load_settings()
    if not s.llm_base_url:
        sys.exit("needs LLM_* settings")
    llm = LLM(s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_reasoning_model, api_keys=s.llm_keys())
    asyncio.run(run(llm))
