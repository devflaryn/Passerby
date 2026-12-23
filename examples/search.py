"""Looks something up on Wikipedia, unattended, and saves a picture.

    python3 -m passerby run examples/search.py "Galata Tower"
"""
import sys

from passerby.script import open_browser

topic = " ".join(sys.argv[1:]) or "Istanbul"

with open_browser(headless=True) as page:
    page.goto("en.wikipedia.org")
    page.fill("input[name=search]", topic)
    page.press("Enter")
    page.wait_for("#firstHeading")
    print(page.text("#firstHeading"), "-", page.url)
    print(page.text("#mw-content-text p:not(.mw-empty-elt)")[:300])
    page.screenshot("result.png")
