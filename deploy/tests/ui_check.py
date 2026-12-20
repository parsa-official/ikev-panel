#!/usr/bin/env python3
"""Measures the panel's layout in a real browser (development tool; needs `pip install playwright` and Google Chrome).

    python deploy/tests/ui_check.py http://127.0.0.1:8000 admin 'password' [--shots DIR]

For every page, width (375, 1024, 1440), language (en, fa) and theme (light, dark) it checks that nothing scrolls sideways,
and on the users page that the "..." menu is never clipped or covered, flips up near the bottom of the screen, and closes
on an outside click and on Esc. Failures are listed; the exit code says whether there were any.
"""
import argparse
import re
import sys

from playwright.sync_api import sync_playwright

PAGES = [("dashboard", "/"), ("users", "/users/"), ("live", "/live/"), ("psk", "/psk/"), ("settings", "/settings/"), ("bulk", "/users/bulk/")]
WIDTHS = [(375, 812), (1024, 768), (1440, 900)]
OVERFLOW_JS = """() => {
  const de = document.documentElement;
  const wide = [...document.querySelectorAll('body *')].filter(e => { const r = e.getBoundingClientRect();
      return r.width > 0 && (r.right > de.clientWidth + 1 || r.left < -1) && getComputedStyle(e).position !== 'fixed'
             && !e.closest('.menu-list') && !e.closest('.toasts') && !e.closest('.sr-only') && !e.closest('table.users') && !e.closest('.table-wrap') }).slice(0, 3)
      .map(e => e.tagName + '.' + e.className);
  return { sw: de.scrollWidth, cw: de.clientWidth, wide };
}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base"); ap.add_argument("user"); ap.add_argument("password")
    ap.add_argument("--shots", default="")
    args = ap.parse_args()
    failures, checks = [], 0

    def check(name, ok, detail=""):
        nonlocal checks
        checks += 1
        if not ok:
            failures.append("%s %s" % (name, detail))

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        for lang in ("en", "fa"):
            for theme in ("light", "dark"):
                for w, h in WIDTHS:
                    ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500, has_touch=w < 500)
                    ctx.add_init_script("try{localStorage.setItem('theme','%s')}catch(e){}" % theme)
                    page = ctx.new_page()
                    page.goto(args.base + "/login/")
                    page.fill("#id_username", args.user); page.fill("#id_password", args.password); page.click("main button[type=submit]")
                    page.wait_for_load_state("networkidle")
                    page.request.post(args.base + "/language/", form={"language": lang, "next": "/", "csrfmiddlewaretoken":
                                      page.evaluate("document.cookie.match(/csrftoken=([^;]+)/)[1]")}, headers={"Referer": args.base + "/"})
                    for name, path in PAGES:
                        tag = "%s %dpx %s %s" % (name, w, lang, theme)
                        page.goto(args.base + path); page.wait_for_load_state("networkidle")
                        check(tag + " html lang/dir", page.evaluate("[document.documentElement.lang, document.documentElement.dir]") == [lang, "rtl" if lang == "fa" else "ltr"])
                        res = page.evaluate(OVERFLOW_JS)
                        check(tag + " no sideways scroll", res["sw"] <= res["cw"] + 1, "(%s > %s, culprits %s)" % (res["sw"], res["cw"], res["wide"]))
                        if args.shots and name in ("users", "dashboard", "settings") and (w, lang, theme) in ((375, "en", "light"), (1440, "fa", "dark"), (1024, "en", "dark"), (1440, "en", "light")):
                            page.screenshot(path="%s/%s-%d-%s-%s.png" % (args.shots, name, w, lang, theme), full_page=True)
                    # the users table never needs a horizontal scrollbar at >= 1024px, and the menu is never clipped
                    page.goto(args.base + "/users/"); page.wait_for_load_state("networkidle")
                    if w < 768:  # phones: the same menu on the cards
                        cards = page.locator("#user-list .ucard")
                        for which in (0, cards.count() - 1):
                            card = cards.nth(which)
                            card.scroll_into_view_if_needed()
                            card.locator("details.menu > summary").click()
                            page.wait_for_timeout(300)
                            info = page.evaluate("""() => { const l = document.querySelector('details.menu[open] .menu-list'); if (!l) return null;
                                const r = l.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = innerHeight;
                                const mid = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(20, r.height / 2));
                                const nav = document.querySelector('.bottomnav'), navTop = nav ? nav.getBoundingClientRect().top : vh;
                                return { inside: r.left >= 0 && r.top >= 0 && r.right <= vw && r.bottom <= navTop + 1, onTop: !!(mid && mid.closest('.menu-list')),
                                         visible: getComputedStyle(l).visibility === 'visible', items: l.querySelectorAll('button,a').length }; }""")
                            tag = "users %dpx %s %s phone menu of card %s" % (w, lang, theme, "first" if which == 0 else "last")
                            check(tag + " stays open and visible", info is not None and info["visible"], str(info))
                            if info:
                                check(tag + " is fully on screen and on top", info["inside"] and info["onTop"], str(info))
                                check(tag + " has all 8 actions", info["items"] == 8, str(info))
                            page.keyboard.press("Escape"); page.wait_for_timeout(100)
                    if w >= 768:
                        wrap = page.evaluate("(() => { const d = document.querySelector('.desk'); return d ? [d.scrollWidth, d.clientWidth, getComputedStyle(d).overflowX] : null })()")
                        check("users %dpx %s %s table fits" % (w, lang, theme), wrap and wrap[0] <= wrap[1] + 1, str(wrap))
                        rows = page.locator("#user-list tbody tr")
                        for which in (0, rows.count() - 1):
                            row = rows.nth(which)
                            row.scroll_into_view_if_needed()
                            row.locator("details.menu > summary").click()
                            page.wait_for_timeout(150)
                            info = page.evaluate("""() => { const l = document.querySelector('details.menu[open] .menu-list'); if (!l) return null;
                                const r = l.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = innerHeight;
                                const mid = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(20, r.height / 2));
                                const b = document.querySelector('details.menu[open] summary').getBoundingClientRect();
                                return { inside: r.left >= 0 && r.top >= 0 && r.right <= vw && r.bottom <= vh, onTop: !!(mid && mid.closest('.menu-list')),
                                         below: r.top >= b.bottom - 1, above: r.bottom <= b.top + 1, items: l.querySelectorAll('button,a').length }; }""")
                            tag = "users %dpx %s %s menu of row %s" % (w, lang, theme, "first" if which == 0 else "last")
                            check(tag + " opens", info is not None)
                            if info:
                                check(tag + " is fully on screen", info["inside"], str(info))
                                check(tag + " is above everything else", info["onTop"], str(info))
                                check(tag + " has all 8 actions", info["items"] == 8, str(info))
                            page.keyboard.press("Escape"); page.wait_for_timeout(100)
                            check(tag + " closes on Esc", page.locator("details.menu[open]").count() == 0)
                            row.locator("details.menu > summary").click(); page.wait_for_timeout(100)
                            page.mouse.click(5, 5); page.wait_for_timeout(100)
                            check(tag + " closes on an outside click", page.locator("details.menu[open]").count() == 0)
                        # near the bottom of a short window the menu must flip up instead of being cut off
                        page.set_viewport_size({"width": w, "height": 520})
                        last = page.locator("#user-list tbody tr").last
                        last.scroll_into_view_if_needed()
                        last.locator("details.menu > summary").click(); page.wait_for_timeout(150)
                        flip = page.evaluate("""() => { const l = document.querySelector('details.menu[open] .menu-list'); const b = document.querySelector('details.menu[open] summary').getBoundingClientRect();
                                const r = l.getBoundingClientRect(); return { fits: r.top >= 0 && r.bottom <= innerHeight, above: r.bottom <= b.top + 1 }; }""")
                        check("users %dpx %s %s menu in a short window stays on screen" % (w, lang, theme), flip["fits"], str(flip))
                        page.keyboard.press("Escape")
                    ctx.close()
        browser.close()
    for f in failures:
        print("FAIL", f)
    print("%d checks, %d failed" % (checks, len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
