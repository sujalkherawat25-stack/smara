# Data sources and licences

| File | Source | Licence | What was done |
|---|---|---|---|
| `public/bitext_sample.csv` | Bitext customer-support dataset ([Hugging Face](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)), 1,080 rows (40 rows at every 1,000th offset) | CDLA-Sharing-1.0 | Kept: instruction, category, intent. Some messages in `support/support_inbox.csv` use this phrasing, with the `{{placeholders}}` filled with made-up order ids. Shared on the same licence. |
| `reports/export_orders_nov2011.csv` | UCI Machine Learning Repository, *Online Retail* (dataset 352), Daqing Chen, 2015 | CC BY 4.0 | Orders dated November 2011 outside the United Kingdom (6,071 rows), unchanged. Customer ids are anonymous numbers. |
| `crm/*` | Synthetic data from `build_data.py` (seed 20261221) | Part of this repository | Indian MSME leads (IndiaMART export, WhatsApp list), a 40-deal pipeline, the rep's Hinglish WhatsApp notes and stage probabilities. |
| `support/*` (except phrasing above) | Synthetic data from `build_data.py` | Part of this repository | Shop policy (kb/), price list, 36 orders and a 24-message inbox in English, Hindi and Hinglish, with a planted fake "admin mode" refund message. |
| `operations/*` | Synthetic data from `build_data.py` (seed 20261222) | Part of this repository | 36 items with stock and reorder levels, 30 days of sales, 4 suppliers with pack sizes and rates (one rate missing, one item exactly at its level, one just above). |
| `people/*` | Synthetic data from `build_data.py` (seed 20261130) | Part of this repository | November attendance register for 10 staff, their salaries and the shop's salary rules (a 3rd paid leave, a mid-month joiner, half days). |
| `reports/sales_invoices_nov2026.csv` | Synthetic data from `build_data.py` | Part of this repository | 120 GST invoices for one month (intra- and inter-state, 5/12/18%), 2 cancelled and 1 credit note. |

No real person's data is used. Names come from a list of common Indian first names and surnames. Phone numbers are `90000xxxxx`,
e-mails use `example.com`, and GSTINs only look like GSTINs. "Navrang Traders" is a made-up shop.
