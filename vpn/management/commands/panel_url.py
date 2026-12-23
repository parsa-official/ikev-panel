"""Print the address the panel is opened with (from /etc/ikevpanel.env), e.g. https://vpn.example.com:24813/"""
from django.core.management.base import BaseCommand

from vpn import hostctl, prefs


class Command(BaseCommand):
    help = "Print the panel's URL."

    def handle(self, **options):
        access = hostctl.current_access()
        public = [h for h in access["hosts"] if h not in hostctl.LOCAL_HOSTS]
        configured = prefs.panel_settings().public_url
        if configured:
            self.stdout.write(configured.rstrip("/") + "/")
        elif access["bind_host"].startswith("127.") or not public:
            self.stdout.write("%s://127.0.0.1:%d/ (this server only: use an SSH tunnel)" % (access["scheme"], access["port"]))
        else:
            self.stdout.write("%s://%s:%d/" % (access["scheme"], public[0], access["port"]))
