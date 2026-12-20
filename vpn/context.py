from . import prefs
from .models import ServerInfo

NAV = {
    "dashboard": "dashboard", "status": "dashboard",
    "live": "live", "live_disconnect": "live",
    "psk": "psk", "psk_regenerate": "psk",
    "settings": "settings",
}


def panel_context(request):
    info = ServerInfo.get()
    name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""
    nav = NAV.get(name) or ("users" if name.startswith(("user", "bulk")) else "")
    return {"panel_server": info.address, "server": info, "ps": prefs.panel_settings(), "nav": nav}
