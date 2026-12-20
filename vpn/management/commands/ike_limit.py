from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from vpn import ikelimit
from vpn.backend import BackendError, get_backend
from vpn.models import PanelSettings


class Command(BaseCommand):
    help = (
        "The per-source-address rate limit on new IKE connections (iptables raw table, rules tagged 'ikevpanel').\n"
        "  apply   make the firewall match the panel's settings (run as root; used at boot by ikevpanel-fw.service)\n"
        "  remove  delete every rule this panel made\n"
        "  status  say what the settings ask for\n"
        "  print   show the iptables commands, without running anything"
    )

    def add_arguments(self, parser):
        parser.add_argument("action", choices=["apply", "remove", "status", "print"])

    def handle(self, *args, **opts):
        ps = PanelSettings.get()
        action = opts["action"]
        if action == "print":
            for a in ("-C", "-D", "-I"):
                self.stdout.write(" ".join(ikelimit.build(a, ps.ike_limit_rate, ps.ike_limit_burst)))
            return
        if action == "status":
            self.stdout.write("rate limit: %s, %d new connections/minute per source address, burst %d" % (
                "ON" if ps.ike_limit_enabled else "OFF", ps.ike_limit_rate, ps.ike_limit_burst))
            return
        backend = get_backend()
        try:
            if action == "remove":
                self.stdout.write("removed %d rule(s)" % backend.ike_limit_remove())
            else:
                state = backend.ike_limit_sync(ps.ike_limit_enabled, ps.ike_limit_rate, ps.ike_limit_burst)
                self.stdout.write("rate limit is %s (backend: %s)" % (state, settings.VPN_BACKEND))
        except BackendError as exc:
            raise CommandError(str(exc))
