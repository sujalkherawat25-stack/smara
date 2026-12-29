"""Business apps (Zoho first; Odoo and Tally can follow) behind one small set of tools.

Plain Python with no Desktop imports, so the hosted agent can use the same rules later. This part reads and saves drafts. It has
no way to send, confirm, issue, pay or delete: `zoho.WRITES` lists every address it may write to, and none of them does.
"""
