#!/usr/bin/env python3
"""Load a dynamic Chromium page before capturing its current state as MHTML."""
import argparse
import sys
import time
from pathlib import Path

from playwright.sync_api import Error, TimeoutError, sync_playwright


# Include the document and overflowing vertical containers (common in SPAs).
# Traverse open shadow roots as well as the ordinary light DOM.
SCROLL = r"""({direction, reset, fraction}) => {
    const roots = [document];
    const elements = [];
    for (const root of roots) {
        for (const el of root.querySelectorAll("*")) {
            elements.push(el);
            if (el.shadowRoot) roots.push(el.shadowRoot);
        }
    }

    const doc = document.scrollingElement;
    const boxes = doc ? [doc] : [];
    for (const el of elements) {
        if (el === doc || el.clientHeight < 60 || el.clientWidth < 60) continue;
        if (el.scrollHeight <= el.clientHeight + 4) continue;
        if (/^(auto|scroll|overlay)$/.test(getComputedStyle(el).overflowY)) boxes.push(el);
    }

    // Native lazy-loaded images can be requested immediately.
    for (const el of elements) {
        if (el.tagName === "IMG" && el.loading === "lazy") el.loading = "eager";
    }

    let moved = 0;
    for (const el of boxes) {
        if (el !== doc && el.getBoundingClientRect().height === 0) continue;
        const before = el.scrollTop;
        const max = Math.max(0, el.scrollHeight - el.clientHeight);
        const delta = Math.max(80, Math.floor(el.clientHeight * fraction));
        const target = reset
            ? (direction === "up" ? max : 0)
            : Math.min(max, Math.max(0, before + (direction === "up" ? -delta : delta)));
        el.scrollTo({top: target, behavior: "instant"});
        if (Math.abs(el.scrollTop - before) > 1) moved++;
    }
    return {
        moved,
        boxes: boxes.length,
        signature: [elements.length, ...boxes.map(b => b.scrollHeight)].join(":")
    };
}"""

EXPAND = r"""({custom, budget}) => {
    const roots = [document];
    const elements = [];
    for (const root of roots) {
        for (const el of root.querySelectorAll("*")) {
            elements.push(el);
            if (el.shadowRoot) roots.push(el.shadowRoot);
        }
    }
    const seen = window.__mhtmlArchiveSeen || (window.__mhtmlArchiveSeen = new WeakSet());
    let opened = 0;
    // Open native disclosure widgets without submitting a form or navigating.
    for (const el of elements) {
        if (opened >= budget) break;
        if (el.tagName === "DETAILS" && !el.open && !seen.has(el)) {
            seen.add(el);
            el.open = true;
            opened++;
        }
    }

    const more = /^(?:(?:show|view|see|read|load)\s+more(?:\s+(?:replies|comments|results|items|messages))?|expand(?:\s+all)?|continue reading|(?:ver|mostrar|leer|cargar)\s+m[aá]s(?:\s+(?:respuestas|comentarios|resultados|elementos|mensajes))?|seguir leyendo|desplegar(?:\s+todo)?)(?:\s*\(\d+\))?(?:\s*[.…]+)?$/i;
    for (const el of elements) {
        if (opened >= budget) break;
        if (!el.isConnected || seen.has(el)) continue;
        const explicit = custom && el.matches(custom);
        const button = el.matches("button, [role=button]");
        if (!explicit && !button) continue;
        if (el.disabled || el.getAttribute("aria-disabled") === "true") continue;
        if (!el.getClientRects().length || getComputedStyle(el).visibility === "hidden") continue;

        const label = (el.getAttribute("aria-label") || el.innerText || "").trim().replace(/\s+/g, " ");
        const isMore = more.test(label);
        const controlled = el.getAttribute("aria-expanded") === "false"
            && el.hasAttribute("aria-controls")
            && !el.hasAttribute("aria-haspopup")
            && !el.closest("nav, header, form, [role=menu], [role=menubar]");
        if (!explicit && !(isMore || controlled)) continue;
        if (!explicit && (el.hasAttribute("aria-haspopup") || el.closest("form"))) continue;
        if (el.getAttribute("aria-expanded") === "true" && !explicit) continue;

        // Once per element. A newly inserted pagination button may be clicked
        // next time; a persistent one can be handled manually.
        seen.add(el);
        el.click();
        opened++;
    }
    return opened;
}"""


def frame_eval(page, script, arg):
    results = []
    for frame in list(page.frames):
        try:
            results.append(frame.evaluate(script, arg))
        except Error as exc:
            # Dynamic iframes can disappear while we traverse them.
            if frame == page.main_frame and not page.is_closed():
                raise
            print(f"Skipping frame: {str(exc).splitlines()[0]}", file=sys.stderr)
    return results


def scroll_pass(page, args, click_budget):
    config = {"direction": args.direction, "fraction": args.step}
    frame_eval(page, SCROLL, dict(config, reset=True))
    page.wait_for_timeout(args.delay)
    previous = None
    stable = 0
    opened = 0

    for i in range(args.max_steps):
        if not args.no_expand and opened < click_budget:
            opened += sum(frame_eval(page, EXPAND, {
                "custom": args.expand_selector, "budget": min(20, click_budget - opened)
            }))
        states = frame_eval(page, SCROLL, dict(config, reset=False))
        moved = sum(state["moved"] for state in states)
        signature = tuple(state["signature"] for state in states)
        stable = stable + 1 if not moved and signature == previous else 0
        previous = signature
        if i % 20 == 0:
            print(f"  step {i + 1}: {sum(s['boxes'] for s in states)} scroll areas, {opened} disclosures")
        if stable >= args.stable_steps:
            return opened, True
        page.wait_for_timeout(args.delay)
    return opened, False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile", type=Path, help="Dedicated persistent browser profile (not your main Chrome profile)")
    parser.add_argument("--manual", action="store_true", help="Pause before automation and before export for login or manual interaction")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--browser-path", help="Optional path to a Chromium executable")
    parser.add_argument("--direction", choices=("down", "up"), default="down")
    parser.add_argument("--delay", type=int, default=500, help="Milliseconds between scroll steps")
    parser.add_argument("--step", type=float, default=0.75, help="Fraction of a viewport scrolled per step")
    parser.add_argument("--max-steps", type=int, default=300, help="Maximum scroll steps per pass")
    parser.add_argument("--stable-steps", type=int, default=5, help="Unchanged steps required at the end")
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--max-clicks", type=int, default=200, help="Approximate disclosure limit per capture")
    parser.add_argument("--no-expand", action="store_true", help="Disable all automatic disclosure interactions")
    parser.add_argument("--expand-selector", help="Additional CSS selector to click; use only for known safe disclosures")
    args = parser.parse_args()
    if args.delay < 0 or args.max_steps < 1 or args.stable_steps < 1 or args.passes < 1 or args.max_clicks < 0 or not 0 < args.step <= 1:
        parser.error("Invalid scroll limits or step (must be > 0 and <= 1)")
    if args.manual and args.headless:
        parser.error("--manual requires a visible browser")

    args.output = args.output.resolve()
    if args.output.suffix.lower() != ".mhtml":
        parser.error("Output filename must end in .mhtml")
    launch = {"headless": args.headless}
    if args.browser_path:
        launch["executable_path"] = args.browser_path
    browser = None
    with sync_playwright() as pw:
        if args.profile:
            context = pw.chromium.launch_persistent_context(str(args.profile.resolve()), **launch)
        else:
            browser = pw.chromium.launch(**launch)
            context = browser.new_context()
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(args.url, wait_until="domcontentloaded", timeout=90_000)
            if args.manual:
                input("Complete login / dismiss overlays, then press ENTER here: ")
            page.wait_for_timeout(args.delay)
            opened = 0
            for n in range(args.passes):
                print(f"Pass {n + 1}/{args.passes} ({args.direction})")
                count, stable = scroll_pass(page, args, max(0, args.max_clicks - opened))
                opened += count
                if not stable:
                    print("Warning: step limit reached; page may contain more content.", file=sys.stderr)
            # Some websites keep connections open indefinitely, so this is bounded.
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except TimeoutError:
                print("Network not idle; continuing with the loaded page.", file=sys.stderr)
            if args.manual:
                input("Review / expand anything else, then press ENTER to export: ")
            start = time.monotonic()
            session = context.new_cdp_session(page)
            try:
                snapshot = session.send("Page.captureSnapshot", {"format": "mhtml"})
            finally:
                session.detach()
            args.output.parent.mkdir(parents=True, exist_ok=True)
            data = snapshot["data"].encode("utf-8")
            args.output.write_bytes(data)
            print(f"Saved {args.output} ({len(data) / 1024 / 1024:.2f} MiB in {time.monotonic() - start:.1f}s)")
        finally:
            context.close()
            if browser:
                browser.close()


if __name__ == "__main__":
    main()
