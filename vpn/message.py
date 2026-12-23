"""The message the admin sends a customer, built ONCE as a structure and rendered three ways:

    🔐 Account – {username}

    Server: `{server}`
    Username: `{username}`
    Password: `{password}`

    📲 Setup: https://host/i/<token>?lang=xx


- "telegram": plain text where only the values (server, username, password) are wrapped in single backticks, so
  Telegram shows each as a separate tap-to-copy monospace value after sending;
- "plain": the same text without backticks, for other apps;
- "html": <code> values and the links as words with a hidden URL (for clipboards that keep HTML on paste).

The "📲 Setup" link opens the setup page of this account for the customer's device. The old Android / guide / iPhone /
status lines can still be added in Settings → Message (off by default). The language is chosen per message (not the
panel's language) and is carried in the links (?lang=), so the pages open in the language of the message. Used by the delivery card and the API
(GET /api/users/<id>/message/), which a Telegram bot can reuse.
"""
from __future__ import annotations

from django.urls import reverse
from django.utils.html import escape
from django.utils.translation import gettext as _, pgettext, override

from . import prefs
from .models import ServerInfo

LANGUAGES = ("en", "fa")
FORMATS = ("telegram", "plain", "html")


def default_language(request=None, conf=None):
    """The language a new message starts in: the "Default message language" setting ("panel" = the admin's language)."""
    conf = conf or prefs.panel_settings()
    if conf.message_language in LANGUAGES:
        return conf.message_language
    lang = getattr(request, "LANGUAGE_CODE", None) if request is not None else None
    return lang if lang in LANGUAGES else prefs.DEFAULT_LANGUAGE


def _base(request):
    from .delivery import customer_base_url

    return customer_base_url(request)


def ca_url(request):
    return _base(request) + reverse("public_ca")


def guide_url(request, lang, device=""):
    url = _base(request) + reverse("guide") + "?lang=" + lang
    return url + "&d=" + device if device else url


def setup_url(request, user, lang):
    """The setup page of this account, in the message's language: https://host/i/<token>?lang=fa"""
    return _base(request) + reverse("setup", args=[user.token]) + "?lang=" + lang


def status_url(request, user, lang):
    return _base(request) + reverse("customer", args=[user.token]) + "?lang=" + lang


def build(user, request, lang, conf=None):
    """{language, dir, title, fields: [{key, label, value}], links: [{key, icon, label, url, extra_label?, extra_value?}]}"""
    from .delivery import existing_client_files, profile_files, public_url

    if lang not in LANGUAGES:
        lang = prefs.DEFAULT_LANGUAGE
    conf = conf or prefs.panel_settings()
    info = ServerInfo.get()
    with override(lang):
        fields = [{"key": "server", "label": _("Server"), "tg": "🌐 " + pgettext("telegram message", "Server"), "value": info.address},
                  {"key": "username", "label": _("Username"), "tg": "👤 " + pgettext("telegram message", "Username"), "value": user.username}]
        if user.has_eap:
            fields.append({"key": "password", "label": _("Password"), "tg": "🔑 " + pgettext("telegram message", "Password"), "value": user.password})
        # one link that opens the right setup for the customer's device; the other lines are optional (Settings → Message)
        links = [{"key": "setup", "icon": "📲", "label": _("Setup"), "url": setup_url(request, user, lang)}]
        p12_ready = user.has_cert and user.files_ready and user.cert_provisioned
        if conf.message_android:
            if p12_ready:
                links.append({"key": "p12", "icon": "🤖", "label": _("Android file"), "url": public_url(request, user, "%s.p12" % user.username),
                              "extra_label": _("file password"), "extra_value": user.p12_password})
            elif user.has_eap and info.own_ca and "ca.pem" in existing_client_files():
                links.append({"key": "android", "icon": "🤖", "label": _("Android certificate"), "url": ca_url(request)})
        if conf.message_guide:
            links.append({"key": "guide", "icon": "📖", "label": _("Setup guide"), "url": guide_url(request, lang)})
        if conf.message_iphone and user.has_eap:
            apple = profile_files(user, info)["apple"]
            if apple:
                links.append({"key": "iphone", "icon": "📱", "label": _("iPhone (open in Safari)"), "url": public_url(request, user, apple)})
        if conf.message_status:
            links.append({"key": "status", "icon": "ℹ️", "label": _("Account status"), "url": status_url(request, user, lang)})
        title = "🔐 %s – %s" % (_("Account"), user.username)
    return {"language": lang, "dir": "rtl" if lang == "fa" else "ltr", "title": title, "fields": fields, "links": links}


def render(msg, fmt):
    if fmt == "html":
        return render_html(msg)
    lines = [msg["title"], ""]
    if fmt == "telegram":
        # each value in its own ``` block: Telegram shows a copy button on each. Nothing after the closing ```.
        for f in msg["fields"]:
            lines += ["%s:" % f.get("tg", f["label"]), "```", str(f["value"] or "").replace("`", ""), "```"]
    else:
        lines += ["%s: %s" % (f["label"], f["value"]) for f in msg["fields"]]
    if msg["links"]:
        lines.append("")
        for link in msg["links"]:
            line = "%s %s: %s" % (link["icon"], link["label"], link["url"])
            if link.get("extra_value"):
                line += " – %s: %s" % (link["extra_label"], link["extra_value"])
            lines.append(line)
    return "\n".join(lines)


def render_html(msg):
    """HTML for the clipboard: <code> values, links as words (the URL is in the link, not in the text)."""
    rows = ["<b>%s</b>" % escape(msg["title"]), ""]
    rows += ["%s: <code>%s</code>" % (escape(f["label"]), escape(f["value"])) for f in msg["fields"]]
    if msg["links"]:
        rows.append("")
        rows.append(" · ".join('<a href="%s">%s %s</a>' % (escape(link["url"]), link["icon"], escape(link["label"])) for link in msg["links"]))
        for link in msg["links"]:
            if link.get("extra_value"):
                rows.append("%s: <code>%s</code>" % (escape(link["extra_label"]), escape(link["extra_value"])))
    return '<div dir="%s">%s</div>' % (msg["dir"], "<br>".join(rows))


def all_formats(user, request, lang, conf=None):
    msg = build(user, request, lang, conf)
    return {"language": lang, "structure": msg, **{fmt: render(msg, fmt) for fmt in FORMATS}}
