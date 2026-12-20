"""Password rules, driven by the panel's settings (numeric-only on/off, generated length).

Generated passwords come from `secrets` (the operating system's secure generator). brooog forbids " and \\ in a
password anyway. The .p12 file password is made by brooog and is shown as it is.
"""
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from .models import generate_password

MIN_LENGTH = 6
MAX_LENGTH = 64
MIN_GENERATED, MAX_GENERATED = 6, 12


def generate(ps):
    return generate_password(length=ps.password_length, numeric=ps.numeric_passwords)


def validate(value, ps):
    """Raise ValidationError (in the active language) when a typed password breaks the rules."""
    if len(value) < MIN_LENGTH:
        raise ValidationError(_("The password must be at least %(n)d characters.") % {"n": MIN_LENGTH})
    if len(value) > MAX_LENGTH:
        raise ValidationError(_("The password can be at most %(n)d characters.") % {"n": MAX_LENGTH})
    if '"' in value or "\\" in value:
        raise ValidationError(_('The password must not contain " or \\.'))
    ascii_digits = value.isascii() and value.isdigit()
    ascii_alnum = value.isascii() and value.isalnum()
    if ps.numeric_passwords and not ascii_digits:
        raise ValidationError(_("Digits only (numeric passwords are turned on in Settings)."))
    if not ps.numeric_passwords and not ascii_alnum:
        raise ValidationError(_("Use only English letters and digits."))
    return value
