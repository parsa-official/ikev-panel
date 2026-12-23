"""Change the panel's port (and optionally its address) from the terminal, the same way the Settings page does:
the env file is rewritten (PANEL_BIND, allowed hosts, CSRF origins), the firewall rule follows, the web unit restarts.

    sudo ikevpanel-manage --as-root panel_access --port 9443 [--address vpn.example.com]
"""
from django.core.management.base import BaseCommand, CommandError

from vpn import hostctl, prefs, sysstat
from vpn.backend import BackendError, get_backend
from vpn.models import PanelSettings


class Command(BaseCommand):
    help = "Change the panel's port (and address); opens the firewall for it and restarts the web service."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, required=True)
        parser.add_argument("--address", default="", help="domain or IP address the panel is opened with (optional)")
        parser.add_argument("--no-restart", action="store_true")

    def handle(self, port, address="", no_restart=False, **options):
        try:
            current = hostctl.current_access()
            hostctl.validate_port(port, current["port"], sysstat.listening_ports())
            hostctl.validate_address(address)
            backend = get_backend()
            url = backend.apply_panel_access(port, address)
        except (hostctl.AccessError, BackendError, OSError) as exc:
            raise CommandError(str(exc))
        ps = PanelSettings.get()
        if ps.public_url or address:
            PanelSettings.objects.filter(pk=ps.pk).update(public_url=url)
            prefs.invalidate()
        if not no_restart:
            try:
                backend.restart_panel_web()
            except BackendError as exc:
                raise CommandError("saved, but the web service did not restart: %s" % exc)
        self.stdout.write(url)
