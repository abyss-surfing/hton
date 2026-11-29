"""Prepare read-only Caddy document roots."""

from io import BytesIO
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

import ingress
from storage import InstallError, digest

WEB_ROOT = Path("/var/www/html")
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_CONTENT = 128 * 1024 * 1024
REPOSITORY = re.compile(r"(?:https://github\.com/)?([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100})")


class PullError(InstallError):
    """The checkout passed preflight, but its fast-forward did not complete."""


def has_checkout(root):
    marker = root / ".git"
    return marker.is_dir() or marker.is_file()


def pull(root):
    marker = root / ".git"
    try:
        if root.resolve() != root or marker.is_symlink():
            raise InstallError("Website checkout must use a real directory and .git")
        owner = root.stat().st_uid
        if marker.stat().st_uid != owner:
            raise InstallError("Website checkout and .git must have the same owner")
        command = ["git", "-C", str(root), "-c", "core.hooksPath=/dev/null", "pull", "--ff-only"]
        if owner == 0:
            if not marker.is_dir() or (marker / "config").is_symlink():
                raise InstallError("Root-owned website checkout requires a local Git directory")
            for path in (*root.parents, root, marker, marker / "config"):
                info = path.stat()
                if info.st_uid != 0 or info.st_mode & 0o022:
                    raise InstallError("Root-owned website checkout must be protected from other users")
        if owner != os.geteuid():
            command = ["runuser", "-u", pwd.getpwuid(owner).pw_name, "--", *command]
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env["GIT_TERMINAL_PROMPT"] = "0"
        subprocess.run(command, check=True, timeout=60, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    except (OSError, KeyError, subprocess.SubprocessError):
        raise PullError("Could not fast-forward the website checkout. Correct its Git access or choose Skip.") from None


def protected_root(root):
    root.mkdir(parents=True, mode=0o755, exist_ok=True)
    info = root.stat()
    if root.resolve() != root or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise InstallError("Website staging requires a protected " + str(root) + " directory")


def generate(root=WEB_ROOT):
    body = (
        b'<!doctype html>\n<html lang="en"><meta charset="utf-8">\n'
        b"<title>Apache-style welcome page</title>\n"
        b"<h1>It works!</h1>\n<p>This is the default website.</p>\n</html>\n"
    )
    try:
        protected_root(root)
        destination = root / ("hton-welcome-" + digest(body))
        if not destination.exists() and not destination.is_symlink():
            with TemporaryDirectory(prefix=".hton-site-", dir=root) as temporary:
                content = Path(temporary) / "site"
                content.mkdir(mode=0o755)
                (content / "index.html").write_bytes(body)
                try:
                    content.rename(destination)
                except OSError:
                    if not destination.is_dir():
                        raise
        return ingress.site_root(str(destination))
    except OSError:
        raise InstallError("Could not prepare the generated welcome page") from None


def stage(repository, root=WEB_ROOT):
    match = REPOSITORY.fullmatch(repository) if isinstance(repository, str) else None
    if not match or match[2] in (".", ".."):
        raise InstallError("Profile site.githubRepository must identify a GitHub owner and repository")
    repo = match[2].removesuffix(".git")
    if repo in ("", ".", ".."):
        raise InstallError("Profile site.githubRepository has an invalid repository name")
    try:
        with urlopen("https://codeload.github.com/" + match[1] + "/" + repo + "/zip/HEAD", timeout=30) as response:
            data = response.read(MAX_ARCHIVE + 1)
        if len(data) > MAX_ARCHIVE:
            raise InstallError("Website repository archive exceeds its size bound")
        protected_root(root)
        destination = root / ("hton-site-" + digest(data))
        if destination.exists() or destination.is_symlink():
            return ingress.site_root(str(destination))
        with TemporaryDirectory(prefix=".hton-site-", dir=root) as temporary:
            content = Path(temporary) / "site"
            content.mkdir(mode=0o755)
            unpack(data, content)
            ingress.webroot(str(content))
            content.rename(destination)
        return destination
    except (OSError, BadZipFile, UnicodeError, RuntimeError, NotImplementedError):
        raise InstallError("Could not prepare the static website from its GitHub repository") from None


def unpack(data, destination):
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if not entries or len(entries) > 4096 or sum(entry.file_size for entry in entries) > MAX_CONTENT:
            raise InstallError("Website repository content exceeds its bounds")
        prefix = entries[0].filename.split("/", 1)[0]
        for entry in entries:
            parts = entry.filename.rstrip("/").split("/")
            if parts[0] != prefix or any(part in ("", ".", "..") or "\\" in part for part in parts):
                raise InstallError("Website archive contains an invalid path")
            if len(parts) == 1 or any(part.startswith(".") for part in parts[1:]):
                continue
            target = destination.joinpath(*parts[1:])
            if entry.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG):
                raise InstallError("Website archive contains a nonregular file")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
