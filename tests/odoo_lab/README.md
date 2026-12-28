# Local Odoo for the Odoo connector's integration test

Odoo Community 19 in Docker on this PC only (port bound to 127.0.0.1), filled with the made-up data of `tests/odoo_sample_data.py`.
Odoo is never bundled with Smara; this is only for tests.

```powershell
docker compose -p smara-odoo-lab -f tests/odoo_lab/docker-compose.yml up -d
powershell -File tests/odoo_lab/make_lab.ps1          # fresh database smara_lab, seeded, and an API key in .\odoo-lab-key.txt (git-ignored)
$env:SMARA_ODOO_LAB_URL = "http://127.0.0.1:18069"; $env:SMARA_ODOO_LAB_DB = "smara_lab"; $env:SMARA_ODOO_LAB_KEY_FILE = (Resolve-Path odoo-lab-key.txt)
python -m pytest tests/test_odoo_lab_integration.py -q
```

Apps installed: CRM, Sales, Purchase, Inventory, Invoicing, and the India localization (`l10n_in`, `l10n_in_sale`,
`l10n_in_purchase_stock`). GST taxes switch on in Odoo only once the company has a valid GSTIN; the seed sets one (made up)
after India's chart of accounts is loaded, because set before it the switch finds no taxes and they stay off.

The test makes drafts and posts in the lab, so it runs once per fresh database: run `make_lab.ps1` again before the next run
(it skips itself, and says so, when it finds Smara's drafts from an earlier run).
