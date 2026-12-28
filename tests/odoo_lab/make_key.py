"""Make an API key for the lab's admin user (runs inside `odoo shell`). The key is written inside the container only."""
import datetime

env = env  # noqa: F821
assert env.cr.dbname.startswith("smara_lab"), "only the local lab database"
admin = env.ref("base.user_admin")
key = env["res.users.apikeys"].with_user(admin)._generate("rpc", "smara-lab", datetime.datetime.now() + datetime.timedelta(days=80))
env.cr.commit()
with open("/tmp/smara_lab_key", "w") as handle:
    handle.write(key)
print("KEY WRITTEN")
