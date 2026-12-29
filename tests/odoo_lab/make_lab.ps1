# Recreates the lab database smara_lab from nothing and seeds it. Local Docker only.
# Odoo writes its log to stderr; Windows PowerShell would treat that as an error, so each step is checked by its exit code instead.
$ErrorActionPreference = "Continue"
$odoo = "smara-odoo-lab-odoo-1"; $db = "smara-odoo-lab-db-1"
$shell = "odoo shell -d smara_lab --db_host db --db_user odoo --db_password odoo-lab-only --no-http"
function Step($what, [scriptblock]$run) {
    $out = & $run 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { $out | Select-Object -Last 20 | Write-Host; throw "Lab step failed: $what" }
    return $out
}
Step "drop the old database" { docker exec $db dropdb -U odoo --if-exists --force smara_lab } | Out-Null
Step "install the apps" { docker exec $odoo odoo -d smara_lab -i crm,sale_management,purchase,stock,account,l10n_in,l10n_in_sale,l10n_in_purchase_stock --db_host db --db_user odoo --db_password odoo-lab-only --stop-after-init --no-http } | Out-Null
Step "copy the seed" { docker exec $odoo mkdir -p /tmp/smara_seed } | Out-Null
foreach ($file in @("$PSScriptRoot\..\odoo_sample_data.py", "$PSScriptRoot\seed_odoo.py", "$PSScriptRoot\make_key.py")) {
    Step "copy $file" { docker cp $file "${odoo}:/tmp/smara_seed/$(Split-Path $file -Leaf)" } | Out-Null
}
$seeded = Step "seed the made-up data" { docker exec $odoo bash -c "$shell < /tmp/smara_seed/seed_odoo.py" }
if (-not ($seeded -match "SEEDED")) { $seeded | Select-Object -Last 30 | Write-Host; throw "The seed did not finish" }
$seeded -match "SEEDED" | Write-Host
$made = Step "make an API key" { docker exec $odoo bash -c "$shell < /tmp/smara_seed/make_key.py" }
if (-not ($made -match "KEY")) { throw "No API key was made" }
docker exec $odoo cat /tmp/smara_lab_key | Set-Content -NoNewline -Encoding ascii odoo-lab-key.txt
Write-Host "Lab ready: database smara_lab, key in $((Resolve-Path odoo-lab-key.txt).Path)"
