"""List the panel's admins, or give one a new random password (printed once, never stored in clear).

    ikevpanel-manage admin_password --list
    ikevpanel-manage admin_password [--username admin] [--create]
"""
import secrets
import string

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError


def random_password(n=16):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


class Command(BaseCommand):
    help = "List the admins, or set a new random password for one (creating it with --create)."

    def add_arguments(self, parser):
        parser.add_argument("--username", default="")
        parser.add_argument("--list", dest="list_admins", action="store_true")
        parser.add_argument("--create", action="store_true", help="create the admin when it does not exist")

    def handle(self, username="", list_admins=False, create=False, **options):
        admins = User.objects.filter(is_superuser=True).order_by("id")
        if list_admins:
            for u in admins:
                self.stdout.write(u.username)
            return
        if not username:
            first = admins.first()
            if first is None:
                raise CommandError("there is no admin yet: use --username NAME --create")
            username = first.username
        user = User.objects.filter(username=username).first()
        if user is None:
            if not create:
                raise CommandError("no user called %s" % username)
            user = User.objects.create_superuser(username, "", None)
        password = random_password()
        user.set_password(password)
        user.is_active = user.is_staff = user.is_superuser = True
        user.save()
        self.stdout.write("username: %s" % user.username)
        self.stdout.write("password: %s" % password)
