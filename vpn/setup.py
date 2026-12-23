"""The setup page: one link per customer (/i/<token>) that shows the right ways to connect for the visitor's device, and
the same page without account data (/g) that may be shared publicly.

Four methods for now (Android TV and desktop apps come later; computers get the Windows text):

    iPhone   "ios-brooog"          the IKEv2 app (App Store)          | "ios-profile"    one .mobileconfig file
    Android  "android-strongswan"  strongSwan + one .sswan file       | "android-brooog" the IKEv2 app (Google Play)

Customers never see the name of the app's maker: the client app is "the IKEv2 app" everywhere they look. Internal keys
keep "brooog".

Every method is a list of steps; a step is a list of "parts" (text, a value with a copy button, buttons, notes) plus
the pictures the admin attached to that step (Settings → Setup guide). Step keys are stable, so a picture stays on its
step even when another step is left out (no own CA, a certificate login...).
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext as _, gettext_lazy

from . import apk, delivery, prefs, profiles
from .models import GuideImage, ServerInfo

APP_STORE_URL = "https://apps.apple.com/us/app/ikev2/id1542583818"
PLAY_IKEV2_URL = "https://play.google.com/store/apps/details?id=com.brooog.vpn"
PLAY_STRONGSWAN_URL = "https://play.google.com/store/apps/details?id=org.strongswan.android"

PLATFORMS = ("ios", "android", "windows")
METHODS = {"ios": ("ios-brooog", "ios-profile"), "android": ("android-strongswan", "android-brooog")}
SETTING_TO_METHOD = {"ios": {"brooog": "ios-brooog", "profile": "ios-profile"},
                     "android": {"strongswan": "android-strongswan", "brooog": "android-brooog"}}

# Settings → Setup guide: the picture slots (method -> steps). Labels are for the admin only.
SLOTS = {
    "ios-brooog": [("install", gettext_lazy("Install the app")), ("add", gettext_lazy("Add VPN Connection")), ("fill", gettext_lazy("Server, username, password")),
                   ("connect", gettext_lazy("Connect"))],
    "ios-profile": [("download", gettext_lazy("Download the profile (Safari)")),
                    ("install", gettext_lazy("Install the profile")), ("enable", gettext_lazy("Turn the VPN on"))],
    "android-strongswan": [("install", gettext_lazy("Install strongSwan")), ("import", gettext_lazy("Import the account")),
                           ("password", gettext_lazy("Password on import (username/password login)")),
                           ("cert", gettext_lazy("Certificate window (certificate login)")), ("connect", gettext_lazy("Connect"))],
    "android-brooog": [("install", gettext_lazy("Install the app")), ("ca", gettext_lazy("Server certificate (own CA only)")),
                       ("fill", gettext_lazy("Server, username, password")), ("connect", gettext_lazy("Connect"))],
    "windows": [("", gettext_lazy("Pictures above the steps"))],
}


# the method's icon on the setup page and in Settings ("profile" = a neutral settings mark: no app behind it)
# the method's name in the URL hash of the setup page (#strongswan, #ikev2, #profile): a shared link opens it
METHOD_SLUGS = {"ios-brooog": "ikev2", "ios-profile": "profile", "android-strongswan": "strongswan", "android-brooog": "ikev2"}
METHOD_ICONS = {"ios-brooog": "ikev2", "ios-profile": "profile", "android-strongswan": "strongswan", "android-brooog": "ikev2"}

# Pictures shipped with the panel (vpn/static/vpn/guide/, made by deploy/tools/build_guide_defaults.py):
# {method: {step: [{"file", "w", "h"}]}}. A step shows the admin's pictures when it has any, otherwise these.
try:
    DEFAULT_IMAGES = json.loads((Path(__file__).resolve().parent / "guide_defaults.json").read_text("utf-8"))
except (OSError, ValueError):
    DEFAULT_IMAGES = {}


# One overview picture per method and language (all steps in one grid), shown at the top of the method card:
# {method: {lang: {"file", "w", "h"}}} (vpn/guide_overviews.json). The admin can set their own in Settings → Setup guide
# («Overview image (FA)» / «(EN)»: the slots "overview-fa" / "overview-en").
try:
    DEFAULT_OVERVIEWS = json.loads((Path(__file__).resolve().parent / "guide_overviews.json").read_text("utf-8"))
except (OSError, ValueError):
    DEFAULT_OVERVIEWS = {}
OVERVIEW_LANGS = ("fa", "en")
OVERVIEW_SLOTS = tuple("overview-%s" % lang for lang in OVERVIEW_LANGS)


def default_overview(device, lang):
    d = DEFAULT_OVERVIEWS.get(device, {}).get(lang)
    return {"src": static("vpn/guide/" + d["file"]), "w": d["w"], "h": d["h"], "default": True} if d else None


def default_slides(device, step):
    return [{"src": static("vpn/guide/" + d["file"]), "w": d["w"], "h": d["h"], "caption": "", "default": True}
            for d in DEFAULT_IMAGES.get(device, {}).get(step, [])]


def slot_ok(device, step):
    if step in OVERVIEW_SLOTS:
        return device in METHOD_ICONS  # the four methods (not Windows)
    return device in SLOTS and step in {key for key, _label in SLOTS[device]}


# ---------------------------------------------------------------- device detection
_IOS = re.compile(r"iPhone|iPad|iPod")


def platform_from_agent(agent):
    """"ios" | "android" | "" (anything else: the page shows tabs). iPadOS that says "Macintosh" is found in the
    browser (navigator.maxTouchPoints), see setup.js."""
    agent = agent or ""
    if _IOS.search(agent):
        return "ios"
    if "Android" in agent:
        return "android"
    return ""


# ---------------------------------------------------------------- parts
def _text(text):
    return {"t": "text", "text": text}


def _list(items, text=""):
    """A short sub-list: one action per line (instead of a chain of arrows)."""
    return {"t": "list", "text": text, "items": list(items)}


def _note(text):
    return {"t": "note", "text": text}


def _tip(text):
    return {"t": "tip", "text": text}


def _buttons(*buttons):
    return {"t": "buttons", "buttons": [b for b in buttons if b]}


def _button(label, url, style="primary", **extra):
    return dict({"label": label, "url": url, "style": style}, **extra)


class Context:
    """What the steps need. `user` None = the public page (/g): no values, no per-user files."""

    def __init__(self, request, user=None):
        self.request = request
        self.user = user
        self.public = user is None
        self.conf = prefs.panel_settings()
        self.info = ServerInfo.get()
        self.own_ca = self.info.own_ca
        self.have = delivery.existing_client_files() if self.own_ca else set()
        self.apks = apk.all_info()
        self.files = delivery.profile_files(user, self.info) if user else {"apple": None, "sswan": None}
        self.sswan_kind = profiles.sswan_kind(user) if user and self.files["sswan"] else None
        self.images = defaultdict(list)
        for img in GuideImage.objects.all():
            self.images[(img.device, img.step)].append(img)

    def value(self, key, label, secret=False):
        """A value with a copy button; on the public page a placeholder («from your message»)."""
        if self.public:
            return {"t": "value", "label": label, "value": None, "secret": False}
        if key == "server":
            value = self.info.address
        elif key == "username":
            value = self.user.username
        elif key == "password":
            value = self.user.password
        else:  # "p12": the file password of a certificate login
            value = self.user.p12_password
        return {"t": "value", "label": label, "value": value, "secret": secret, "ltr": True}

    def server(self):
        if self.public:  # the public page has no values at all, not even the server: they are in the customer's message
            return {"t": "value", "label": _("Server"), "value": None, "secret": False}
        return {"t": "value", "label": _("Server"), "value": self.info.address or None, "secret": False, "ltr": True}

    def file_url(self, name):
        return reverse("customer_download", args=[self.user.token, name])

    def ca_url(self, name):
        """Short public link of a CA file (/ca, /ca.mobileconfig), or "" when this server needs none / has none yet."""
        from .views_guide import CA_ROUTES, CA_URL_NAMES

        route = {"ca.pem": "ca", "ca.mobileconfig": "ca.mobileconfig", "ca.cer": "ca.cer"}[name]
        if not self.own_ca or CA_ROUTES[route][0] not in self.have:
            return ""
        return reverse(CA_URL_NAMES[route])

    def slides(self, device, step, lang):
        """The admin's pictures of this step, or the pictures shipped with the panel when there are none."""
        own = self.images.get((device, step), [])
        if not own:
            return default_slides(device, step)
        return [{"src": reverse("guide_image", args=[img.file]), "w": img.width, "h": img.height,
                 "caption": (img.caption_fa if lang == "fa" else img.caption_en) or (img.caption_en or img.caption_fa)}
                for img in own]

    def overview(self, device, lang):
        """The overview picture of a method in the page's language: the admin's, else the one shipped, else None."""
        lang = lang if lang in OVERVIEW_LANGS else "en"
        own = self.images.get((device, "overview-%s" % lang), [])
        if own:
            img = own[0]
            return {"src": reverse("guide_image", args=[img.file]), "w": img.width, "h": img.height, "default": False}
        return default_overview(device, lang)

    def get_app(self, app, store):
        """Step 1 of a method with an app: the app icon, the store badge and (Android, when uploaded) the APK badge."""
        part = {"t": "get", "icon": app, "store": store, "apk": None}
        if store == "apple":
            part["store_url"] = APP_STORE_URL
            return part
        part["store_url"] = PLAY_STRONGSWAN_URL if app == "strongswan" else PLAY_IKEV2_URL
        found = self.apks.get(app)  # only strongSwan is hosted; the IKEv2 app is Google Play only
        if found:
            part["apk"] = {"url": found["url"], "version": found["version"], "size": found["size"]}
        return part


def _from_message():
    return _("Use the 📲 Setup link in your message for this step: it has your own file.")


# ---------------------------------------------------------------- the four methods
def _ios_app(c):
    steps = [("install", [_text(_("Install the IKEv2 app:")), c.get_app("ikev2", "apple")])]
    # no server-certificate step here: the app connects without it (tested); the profile method carries the CA itself
    steps.append(("add", [_text(_("Open the app and tap «Add VPN Connection»."))]))
    steps.append(("fill", [_text(_("Type any name. In Server put this:")), c.server(),
                           _text(_("Make sure «Password (EAP)» is selected.")),
                           c.value("username", _("Username")), c.value("password", _("Password"), secret=True),
                           _text(_("Then tap Save."))]))
    steps.append(("connect", [_text(_("Tap the connection to connect. The first time, the iPhone asks to add a VPN: Allow."))]))
    return {"steps": steps, "after": [_note(_("Ignore the 'Need a server' banner inside the app, you don't need it."))]}


def _ios_profile(c):
    # one step: download in Safari. The link button is for a page opened inside Telegram (profiles install only from Safari)
    get = [_list([_("Tap «Install profile»"), _("Tap Allow")])]
    copy_link = _button(_("Copy link"), "", "default", copy_page=True)
    if c.public:
        get += [_buttons(copy_link), _note(_from_message())]
    else:
        get.append(_buttons(_button(_("Install profile"), c.file_url(c.files["apple"]), "primary", download=True), copy_link))
    get.append(_note(_("If it's open in Telegram, copy the link and open it in Safari.")))
    steps = [("download", get)]
    install = [_list([_("Tap «Profile Downloaded» at the top"), _("Tap Install"), _("Enter the phone's passcode"),
                      _("Tap Install again")], text=_("Open Settings:"))]
    if not c.conf.profile_password:
        install += [_text(_("When it asks for the VPN password, enter:")), c.value("password", _("Password"), secret=True)]
    steps.append(("install", install))
    name = c.conf.display_name(c.user.username) if c.user else c.conf.display_name("…")
    steps.append(("enable", [_list([_("Open Settings"), _("Tap VPN"), _("Turn on «%(name)s»") % {"name": name}])]))
    return {"steps": steps, "after": [_tip(_("To turn it on quickly, use Control Center or the Shortcuts app."))]}


def _import_list():
    return _list([_("Tap «Import account»"), _("Open the file with strongSwan"), _("Tap Import")])


def _android_strongswan(c):
    steps = [("install", [_text(_("Install the strongSwan app:")), c.get_app("strongswan", "google")])]
    if c.public:
        steps.append(("import", [_import_list(), _note(_from_message())]))
    else:
        steps.append(("import", [_import_list(),
                                 _buttons(_button(_("Import account"), c.file_url(c.files["sswan"]), download=True)),
                                 _note(_("If it doesn't open from the notification, open it from Chrome's Downloads."))]))
    if c.sswan_kind == "cert":
        # the profile carries a passwordless copy of the certificate: nothing to type
        steps.append(("cert", [_text(_("A second window for installing a certificate appears. That's normal, it's your account's: OK / Install."))]))
    else:  # username and password (also on the public page, the common case)
        steps.append(("password", [_text(_("Enter the password while importing:")), c.value("password", _("Password"), secret=True)]))
    steps.append(("connect", [_text(_("Tap the account. The first time, Android asks to allow the VPN connection: OK. Done."))]))
    return {"steps": steps, "after": []}


def _android_app(c):
    steps = [("install", [_text(_("Install the IKEv2 app:")), c.get_app("ikev2", "google")])]
    ca = c.ca_url("ca.pem")
    if ca:
        # Checked on the app's own guide screenshot: Add VPN → «Server CA Certificate» → import a .crt/.cer/.pem/.der file
        steps.append(("ca", [_text(_("Download the server certificate file and, when the app asks for the server certificate, pick this file.")),
                             _buttons(_button(_("Download certificate"), ca, download=True))]))
    steps.append(("fill", [_text(_("Tap «Add VPN Connection». Server:")), c.server(),
                           _text(_("Select «Password (EAP)».")),
                           c.value("username", _("Username")), c.value("password", _("Password"), secret=True),
                           _text(_("Then tap Save."))]))
    steps.append(("connect", [_text(_("Tap the connection and allow the VPN."))]))
    return {"steps": steps, "after": []}


BUILDERS = {"ios-brooog": _ios_app, "ios-profile": _ios_profile, "android-strongswan": _android_strongswan, "android-brooog": _android_app}


def method_titles():
    return {"ios-brooog": _("IKEv2 app"), "ios-profile": _("Profile (one file)"),
            "android-strongswan": _("strongSwan app"), "android-brooog": _("IKEv2 app")}


def available(c, key):
    """Can this account (or anybody, on the public page) use this method?"""
    if c.public:
        return True
    u = c.user
    if key in ("ios-brooog", "android-brooog"):
        return u.has_eap and bool(c.info.address)
    if key == "ios-profile":
        return bool(c.files["apple"])
    return bool(c.files["sswan"])  # android-strongswan


def _method(c, key, lang, recommended):
    built = BUILDERS[key](c)
    steps = []
    for n, (step_key, parts) in enumerate(built["steps"], 1):
        steps.append({"key": step_key, "n": n, "parts": parts, "slides": c.slides(key, step_key, lang)})
    return {"key": key, "slug": METHOD_SLUGS[key], "title": method_titles()[key], "icon": METHOD_ICONS[key], "recommended": recommended, "steps": steps,
            "after": built["after"], "overview": c.overview(key, lang)}


def _windows_steps(ca, has_script):
    steps = []
    if ca:
        steps.append([_list([_("Double-click %(file)s") % {"file": ca}, _("Click Install Certificate"), _("Choose Local Machine"),
                             _("Choose «Place all certificates in the following store»"),
                             _("Choose Trusted Root Certification Authorities")], text=_("Install %(file)s once:") % {"file": ca})])
    if has_script:
        steps.append([_list([_("Right-click windows-setup.ps1"), _("Choose «Run with PowerShell» (as administrator)")],
                            text=_("Easiest: run the setup script.")), _note(_("It adds the VPN for you."))])
    steps.append([_list([_("Open Settings"), _("Click Network & internet"), _("Click VPN"), _("Click Add VPN")],
                        text=_("Or add it by hand:") if has_script else _("Add the VPN:")),
                  _list([_("VPN provider: Windows (built-in)"), _("Server name: the server above"), _("VPN type: IKEv2"),
                         _("Type of sign-in info: User name and password"), _("Type the username and password from above, then Save"),
                         _("Click Connect")], text=_("Fill in:"))])
    return steps


def _windows(c, lang):
    ca = c.ca_url("ca.cer")
    files = []
    if c.public:
        if ca:
            files.append({"name": "ca.cer", "url": ca})
    else:
        if ca:
            files.append({"name": "ca.cer", "url": reverse("customer_file", args=[c.user.token, "ca.cer"])})
        if "windows-setup.ps1" in c.have:
            files.append({"name": "windows-setup.ps1", "url": reverse("customer_file", args=[c.user.token, "windows-setup.ps1"])})
    has_script = any(f["name"] == "windows-setup.ps1" for f in files)
    values = [c.server()]
    if c.public or c.user.has_eap:
        values += [c.value("username", _("Username")), c.value("password", _("Password"), secret=True)]
    return {"values": values, "files": files, "steps": _windows_steps("ca.cer" if ca else "", has_script),
            "slides": c.slides("windows", "", lang), "usable": c.public or c.user.has_eap}


def build(request, user=None, lang="en"):
    """Everything the template needs: {"platforms": {ios|android: {methods: [...]}, windows: {...}}, "detected": ...}."""
    c = Context(request, user)
    choice = {"ios": SETTING_TO_METHOD["ios"].get(c.conf.setup_ios, "ios-brooog"),
              "android": SETTING_TO_METHOD["android"].get(c.conf.setup_android, "android-strongswan")}
    platforms = {}
    for platform, keys in METHODS.items():
        usable = [k for k in keys if available(c, k)]
        first = choice[platform] if choice[platform] in usable else (usable[0] if usable else None)
        ordered = ([first] if first else []) + [k for k in usable if k != first]
        platforms[platform] = {"key": platform, "methods": [_method(c, k, lang, k == first) for k in ordered]}
    platforms["windows"] = dict(_windows(c, lang), key="windows")
    detected = platform_from_agent(request.META.get("HTTP_USER_AGENT", ""))
    # the GPL line goes in the page footer, only when the panel itself hands out the strongSwan APK
    gpl = apk.SOURCE_URL if c.apks.get("strongswan") else ""
    return {"platforms": platforms, "detected": detected, "public": c.public, "gpl_source": gpl}
