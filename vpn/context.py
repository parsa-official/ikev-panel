from .models import ServerInfo


def panel_context(request):
    info = ServerInfo.get()
    return {"panel_server": info.address, "server": info}
