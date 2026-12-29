"""Frozen native CLI entry: no legacy execution runtime bundled."""
import sys
from smara.native_runtime import main

if sys.argv[1:2] in (["--native-goals"], ["--native-mail-connect"], ["--native-teach"], ["--native-voice"]):
    from smara.native_management import main as manage_main
    raise SystemExit(manage_main(sys.argv[1:]))

if sys.argv[1:2] == ["--native-tools"]:
    from smara.native_tools import main as tools_main
    raise SystemExit(tools_main(sys.argv[2:]))
if sys.argv[1:2] == ["--native-browser"]:
    from smara.native_browser import main as browser_main
    raise SystemExit(browser_main(sys.argv[2:]))
if sys.argv[1:2] == ["--native-docs"]:
    from smara.native_docs import main as docs_main
    raise SystemExit(docs_main(sys.argv[2:]))
if sys.argv[1:2] == ["--native-odoo"]:
    from smara.native_odoo import main as odoo_main
    raise SystemExit(odoo_main(sys.argv[2:]))
if sys.argv[1:2] == ["--native-computer"]:
    from smara.native_computer import main as computer_main
    raise SystemExit(computer_main(sys.argv[2:]))
raise SystemExit(main())
