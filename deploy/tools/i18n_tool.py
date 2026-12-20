#!/usr/bin/env python3
"""Maintains locale/fa/LC_MESSAGES/django.po and django.mo without needing gettext installed (needs `pip install polib`).

  python deploy/tools/i18n_tool.py update    find every translatable string in the templates and Python code and add the
                                             new ones to django.po (existing translations are kept)
  python deploy/tools/i18n_tool.py check     fail if a string has no Persian translation, or the .mo is out of date
  python deploy/tools/i18n_tool.py compile   write django.mo from django.po

It uses the same scanners as `manage.py makemessages` (Django's template scanner and Python's ast). On a machine that
has gettext you can use `manage.py makemessages -l fa` and `manage.py compilemessages` instead; the .mo is committed
so that servers do not need gettext at all.
"""
import ast
import os
import re
import sys
from pathlib import Path

import polib

ROOT = Path(__file__).resolve().parents[2]
PO = ROOT / "locale" / "fa" / "LC_MESSAGES" / "django.po"
MO = PO.with_suffix(".mo")
SKIP_PARTS = {"migrations", "tests", "venv", "tools", "__pycache__", "locale"}

SINGLE = {"_", "gettext", "gettext_lazy", "gettext_noop", "ugettext"}
PLURAL = {"ngettext", "ngettext_lazy"}
CONTEXT = {"pgettext", "pgettext_lazy"}
CONTEXT_PLURAL = {"npgettext", "npgettext_lazy"}


def _name(func):
    return func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")


def _const(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def strings_in_source(source, where):
    """Yield (msgctxt, msgid, msgid_plural, location) for every translatable call in Python source."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise SystemExit("cannot parse %s: %s" % (where, exc))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name, args = _name(node.func), node.args
        loc = "%s:%d" % (where, getattr(node, "lineno", 0))
        if name in SINGLE and args and _const(args[0]) is not None:
            yield None, _const(args[0]), None, loc
        elif name in PLURAL and len(args) >= 2 and _const(args[0]) is not None and _const(args[1]) is not None:
            yield None, _const(args[0]), _const(args[1]), loc
        elif name in CONTEXT and len(args) >= 2 and _const(args[0]) is not None and _const(args[1]) is not None:
            yield _const(args[0]), _const(args[1]), None, loc
        elif name in CONTEXT_PLURAL and len(args) >= 3 and all(_const(a) is not None for a in args[:3]):
            yield _const(args[0]), _const(args[1]), _const(args[2]), loc


_LIT = r"""(u?(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"))"""
_CALLS = [
    (re.compile(r"\bgettext\(\s*%s\s*\)" % _LIT), lambda g: (None, g[0], None)),
    (re.compile(r"\bngettext\(\s*%s\s*,\s*%s\s*," % (_LIT, _LIT)), lambda g: (None, g[0], g[1])),
    (re.compile(r"\bpgettext\(\s*%s\s*,\s*%s\s*\)" % (_LIT, _LIT)), lambda g: (g[0], g[1], None)),
    (re.compile(r"\bnpgettext\(\s*%s\s*,\s*%s\s*,\s*%s\s*," % (_LIT, _LIT, _LIT)), lambda g: (g[0], g[1], g[2])),
]


def strings_in_template(pseudo, where):
    """Django's template scanner turns a template into pseudo-code where every {% trans %} / {% blocktrans %} is a
    gettext(u'...') call (the rest is blanked out); xgettext reads it with a lexer, and so do we."""
    for pattern, build in _CALLS:
        for m in pattern.finditer(pseudo):
            literals = [ast.literal_eval(g) for g in m.groups()]
            ctx, msgid, plural = build(literals)
            yield ctx, msgid, plural, "%s:%d" % (where, pseudo.count("\n", 0, m.start()) + 1)


def extract():
    import django
    from django.conf import settings

    if not settings.configured:
        os.environ.setdefault("DJANGO_SETTINGS_MODULE", "panel.settings")
        os.environ.setdefault("VPN_BACKEND", "fake")
        sys.path.insert(0, str(ROOT))
        django.setup()
    from django.utils.translation.template import templatize

    found = {}
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT)
        if SKIP_PARTS & set(rel.parts) or path.suffix not in (".py", ".html"):
            continue
        text = path.read_text("utf-8")
        if path.suffix == ".html":
            scanner = strings_in_template(templatize(text), str(rel))
        else:
            scanner = strings_in_source(text, str(rel))
        for ctx, msgid, plural, loc in scanner:
            key = (ctx, msgid, plural)
            found.setdefault(key, []).append(loc)
    return found


def load_po():
    if PO.exists():
        return polib.pofile(str(PO))
    po = polib.POFile()
    po.metadata = {
        "Project-Id-Version": "ikev-panel", "Language": "fa", "MIME-Version": "1.0",
        "Content-Type": "text/plain; charset=UTF-8", "Content-Transfer-Encoding": "8bit",
        "Plural-Forms": "nplurals=1; plural=0;",
    }
    return po


def update():
    found = extract()
    po = load_po()
    old = {(e.msgctxt, e.msgid, e.msgid_plural or None): e for e in po}
    new = polib.POFile()
    new.metadata = po.metadata
    added = 0
    for (ctx, msgid, plural), locs in sorted(found.items(), key=lambda kv: (kv[0][1].lower(), kv[0][0] or "")):
        entry = old.get((ctx, msgid, plural))
        if entry is None:
            entry = polib.POEntry(msgctxt=ctx, msgid=msgid, msgid_plural=plural or "")
            if plural:
                entry.msgstr_plural = {0: ""}
            added += 1
        entry.occurrences = [(l.rsplit(":", 1)[0], l.rsplit(":", 1)[1]) for l in sorted(set(locs))[:3]]
        new.append(entry)
    gone = len(old) - (len(new) - added)
    new.save(str(PO))
    print("django.po: %d strings (%d new, %d no longer used and removed)" % (len(new), added, gone))
    return new


def untranslated(po):
    bad = []
    for e in po:
        text = e.msgstr_plural.get(0, "") if e.msgid_plural else e.msgstr
        if not text.strip() or "fuzzy" in e.flags:
            bad.append(e)
    return bad


_PLACEHOLDER = re.compile(r"%\([a-z_]+\)[sd]|%[sd]")


def placeholder_problems(po):
    """A translation must use exactly the same %(name)s placeholders as the English text, or formatting it would fail."""
    problems = []
    for e in po:
        pairs = [(e.msgid, e.msgstr)] if not e.msgid_plural else [(e.msgid, e.msgstr_plural.get(0, ""))]
        for src, dst in pairs:
            if sorted(_PLACEHOLDER.findall(src)) != sorted(_PLACEHOLDER.findall(dst)):
                problems.append((src, dst))
    return problems


def compile_mo():
    po = polib.pofile(str(PO))
    po.save_as_mofile(str(MO))
    print("wrote %s (%d bytes)" % (MO.relative_to(ROOT), MO.stat().st_size))


def check():
    found = extract()
    po = load_po()
    have = {(e.msgctxt, e.msgid, e.msgid_plural or None) for e in po}
    missing = [k for k in found if k not in have]
    stale = [k for k in have if k not in found]
    bad = untranslated(po)
    problems = 0
    for ctx, msgid, plural in missing:
        print("not in django.po (run `update`):", repr(msgid)); problems += 1
    for e in bad:
        print("untranslated:", repr(e.msgid)); problems += 1
    for ctx, msgid, plural in stale:
        print("no longer used (run `update`):", repr(msgid)); problems += 1
    for src, dst in placeholder_problems(po):
        print("placeholders differ:", repr(src), "->", repr(dst)); problems += 1
    if not MO.exists():
        print("django.mo is missing (run `compile`)"); problems += 1
    elif MO.stat().st_mtime + 2 < PO.stat().st_mtime:
        print("django.mo is older than django.po (run `compile`)"); problems += 1
    print("OK: %d strings, all translated" % len(found) if not problems else "%d problem(s)" % problems)
    return 1 if problems else 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "update":
        update()
    elif cmd == "compile":
        compile_mo()
    elif cmd == "check":
        sys.exit(check())
    else:
        print(__doc__)
        sys.exit(2)
