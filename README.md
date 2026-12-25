# MHTML Archiver

Capture a loaded Chromium page using Playwright and Chrome DevTools Protocol.

## Setup

    python -m pip install -r requirements.txt
    python -m playwright install chromium

## Usage

    python capture.py "https://example.com" "page.mhtml"
    python capture.py "https://example.com" "page.mhtml" --manual --profile "./profile"
    python capture.py "https://example.com" "page.mhtml" --direction up --max-steps 1000
    python capture.py "https://example.com" "page.mhtml" --no-expand

The browser is visible by default. It scrolls the main document and scrollable
vertical elements, including accessible frames and open shadow roots.
The script opens native details and common disclosure buttons; use
`--expand-selector` for a known website-specific CSS selector. Automatic
clicking is heuristic: it can miss controls or trigger unwanted site actions,
so use `--no-expand --manual` on sensitive pages.

A dedicated persistent browser profile can retain login state. Do not reuse
your regular Chrome/Edge profile. Captured pages may contain private data:
store and share the MHTML accordingly.

MHTML is a snapshot, not an offline application. Content removed by
virtualization, mutually exclusive accordion panels, unloaded resources,
video/audio streams, and script-generated canvas may not be retained.
Infinite feeds are limited by `--max-steps`, `--passes` and `--max-clicks`.
For slow sites increase `--delay` and `--stable-steps`.
