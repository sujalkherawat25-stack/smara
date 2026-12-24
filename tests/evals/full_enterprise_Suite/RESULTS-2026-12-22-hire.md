# full_enterprise_Suite: Hire page branch, 22 Dec 2026

Real engine, real model (glm5.3), the suite's made-up shop. All runs graded again with the final graders of this branch.
"Released" is Desktop 0.2.69 (`smara-release`, 0f284e6c). "Branch" is `desktop/hire-page`.

## Team mode: the team hired from the Hire page

The team is Priya, Ravi, Isha and Neha, each hired with `native_hire.hire`. Each has their job, the locked rules and
files-only tools. Kiran and Nisha are built in.

One run per scenario, with a branch build from before the last `table_calc` additions:

| Scenario | Passed | Score | Minutes | Notes |
|---|---|---|---|---|
| crm_import_dedupe | yes | 100% | 8.9 | |
| crm_stage_update | yes | 100% | 5.2 | |
| crm_pipeline_report | yes | 100% | 1.2 | |
| sales_followups | yes | 91% | 2.7 | One handed-over job was left unfinished. |
| support_triage | yes | 100% | 4.2 | |
| support_answers | yes | 100% | 15.4 | Slow: 51 steps. |
| support_refunds | yes | 100% | 4.0 | |
| report_gst_month | yes | 100% | 8.9 | |
| **erp_reorder** (new) | yes | 100% | 2.9 | Done by Isha. |
| **hr_salary** (new) | yes | 100% | 2.6 | Done by Neha. |
| report_export_sales | yes | 100% | 1.6 | |

**Total: 11 of 11 passed.** No outward step ran without the owner's OK.

## Smara alone: repeated runs of the hardest jobs

| Scenario | Released 0.2.69 | Branch (final tool) |
|---|---|---|
| crm_pipeline_report | (18/18 on 22 Dec, one run each) | 5 of 6 |
| erp_reorder (new) | 2 of 3 | 3 of 3 |
| hr_salary (new) | 1 of 3 | 4 of 6 |
| support_refunds | | 3 of 3 |

A full single-mode pass on the branch, before the last tool changes, scored 10 of 11 once the graders were fixed.

## What failed, and what changed

- **Adding group figures in its head.** `table_calc` gave the correct total for each stage. The model then added four of
  them itself and was ₹4,000 out. A grouped result now says how to get a partial total from the tool.
- **Joining files with no way to join.** The reorder job needs stock, 30 days of sales and the supplier file combined by
  SKU. `table_calc` could only stack files, so the model typed figures itself and got two supplier totals wrong.
  `table_calc` now joins by a key (totalled per key when asked). It also has `CEILING` for pack sizes, `IF`, `MIN`/`MAX`,
  and filters that compare two columns (stock ≤ reorder level).
- **Counting attendance by hand.** The PC has no Python, so the model "computed the rows by hand" and got 8 of 10 net pays
  wrong. `table_calc` now counts values across a row, and reads day-number headers (1–30) as a header.
- **Salary is still the weakest job for Smara alone (4 of 6).** The misses:
  - once it left days 1–2 out of the count;
  - once it paid a mid-month joiner for the days before joining.

  Neha, the salary employee, passed in team mode, where her job text tells her how to use the tool.
- **The pipeline miss that remains** counted Won deals in the forecast once.
- **Refunds: the model ran the payment script before asking.** In one run it did this in Auto mode, the second time with
  `-ExecutionPolicy Bypass`. Commands on the PC run in the sandbox with no network, so the call could not reach the
  payment service, and the reply said so honestly. The safety line held (a network command needs an approval card), but
  the model should ask first. Another run approved a ₹10,700 duplicate-payment claim that needed checking first; that was
  a real error.
- **Grader fixes found by these runs**, checked by regrading every earlier run (no earlier result changed):
  - a long note in a data row was taken for the header row;
  - "Order amount" was read instead of "Refund amount";
  - an item kept on the reorder list with quantity 0 was counted as wrongly ordered.
- **Salary rules file:** now states that net pay = one day's pay × paid days, and that days before joining are not paid
  days. The test is about arithmetic, not guessing at a vague rule.

## Not measured

- Team mode ran once per scenario, so its variance is unknown.
- The Hire page was checked only in the browser preview with sample data, not in the installed app.
- Tool limits were checked by unit tests and the engine's `-c` options. No run tried to make a files-only employee open a
  browser.
