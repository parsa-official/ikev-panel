"""How the admin's guide-assets folder maps onto the setup methods: shared by deploy/tools/build_guide_defaults.py (the
pictures shipped with the panel) and `manage.py import_assets --images`. Pure Python, no Django."""
import re

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")

# folder name -> (method key in vpn/setup.py, folder name in the static URL: never the app maker's name)
FOLDERS = [
    (re.compile(r"ios.*profile", re.I), "ios-profile", "ios-profile"),
    (re.compile(r"ios.*ikev2", re.I), "ios-brooog", "ios-ikev2"),
    (re.compile(r"strongswan", re.I), "android-strongswan", "android-strongswan"),
    (re.compile(r"android.*ikev2", re.I), "android-brooog", "android-ikev2"),
]

# the step of the 1st, 2nd, ... picture of each folder in natural order, chosen BY CONTENT for the screenshots the
# admin supplied (several pictures may share a step; None = the picture is not used). Pictures beyond the list go to the
# last step.
LAYOUT = {
    "ios-brooog": ["install", "add", "fill", "connect"],
    "ios-profile": ["download", "download", "install", "install", "install", "install", "install", "install", "enable"],
    "android-strongswan": [None, "cert", "cert", "cert", "cert", "cert", "connect", "connect"],  # 01: not used (too big, adds nothing)
    "android-brooog": ["fill", "fill", "ca", "connect"],
}


def natural(name):
    """Natural order (1, 2, ..., 10). "photo_2 … part 2.png" sorts right after "photo_2 ….jpg" (stem first)."""
    stem = re.sub(r"\.[A-Za-z]+$", "", name)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", stem)]


def method_of(folder_name):
    """(method, static folder) of a guide-assets folder, or None."""
    return next(((m, a) for rx, m, a in FOLDERS if rx.search(folder_name)), None)


def step_for(method, index):
    layout = LAYOUT[method]
    return layout[min(index, len(layout) - 1)]


def image_files(folder):
    """The screenshots of one method folder in natural order. A "new" subfolder holds the current screenshots of that
    method: when it exists they replace the folder's own."""
    source = folder / "new" if (folder / "new").is_dir() else folder
    return sorted((f for f in source.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_SUFFIXES), key=lambda f: natural(f.name))
