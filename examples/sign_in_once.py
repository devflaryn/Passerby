"""Sign in by hand once. Later runs are signed in already, with no password in the script.

    python3 -m passerby run examples/sign_in_once.py https://example.com/account "text=Sign out"

The second argument is something only shown when signed in.
"""
import sys

from passerby.script import open_browser

address, signed_in = sys.argv[1:3]

with open_browser(profile="scripts") as page:  # keeps cookies between runs
    page.goto(address)
    if not page.exists(signed_in):
        page.ask_person("Sign in in the browser window, then press Enter here: ")
        page.goto(address)
    page.wait_for(signed_in)
    print("Signed in. Your steps go here.")
