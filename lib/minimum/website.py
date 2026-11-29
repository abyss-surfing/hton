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
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

import ingress
import website_reader
from storage import InstallError, digest

WEB_ROOT = Path("/var/www/html")
MAX_CONTENT = 128 * 1024 * 1024
GITHUB_SHORTHAND = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}")
SSH_REMOTE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]*@[A-Za-z0-9.-]+):(.+)")
REMOTE_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
PATH_PART = re.compile(r"[A-Za-z0-9_.-]+")


def parse_repository(value):
    """Return a validated HTTPS or SSH URL, preserving host, port and path."""
    error = InstallError("Website repository must be a remote HTTPS or SSH URL without embedded credentials")
    if not isinstance(value, str) or not value.isascii() or any(
        char.isspace() or ord(char) < 32 or char in "?#\\%" for char in value
    ):
        raise error
    if GITHUB_SHORTHAND.fullmatch(value):
        value = "https://github.com/" + value
    else:
        ssh_remote = SSH_REMOTE.fullmatch(value)
        if ssh_remote:
            value = f"ssh://{ssh_remote[1]}/{ssh_remote[2]}"
    try:
        remote = urlsplit(value)
        host, port = remote.hostname, remote.port
    except ValueError:
        raise error from None
    if (remote.scheme not in ("https", "ssh") or not host or not REMOTE_HOST.fullmatch(host)
            or port == 0 or remote.password is not None
            or (remote.scheme == "https" and remote.username is not None)
            or (remote.username is not None
                and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", remote.username))):
        raise error
    parts = remote.path.removeprefix("/").split("/")
    if (len(parts) < 2 or any(not PATH_PART.fullmatch(part) or part in (".", "..") for part in parts)
            or parts[-1].removesuffix(".git") in ("", ".", "..")):
        raise error
    return remote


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


def stage(repository, root=None, *, secrets, ask=None):
    remote = parse_repository(repository)
    if not SSH_REMOTE.fullmatch(repository):
        repository = remote.geturl()
    root = WEB_ROOT if root is None else root
    try:
        data = website_reader.archive(repository, remote, secrets, ask)
        if len(data) > website_reader.ARCHIVE_LIMIT:
            raise InstallError("Website repository archive exceeds its size bound")
        protected_root(root)
        destination = root / ("hton-site-" + digest(data))
        if not destination.exists() and not destination.is_symlink():
            with TemporaryDirectory(prefix=".hton-site-", dir=root) as temporary:
                content = Path(temporary) / "site"
                content.mkdir(mode=0o755)
                unpack(data, content)
                ingress.webroot(str(content))
                try:
                    content.rename(destination)
                except OSError:
                    if not destination.is_dir():
                        raise
        return ingress.site_root(str(destination))
    except (OSError, BadZipFile, UnicodeError, RuntimeError, NotImplementedError):
        raise InstallError("Could not prepare the static website from its Git repository") from None


def unpack(data, destination):
    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        if not entries or len(entries) > 4096 or sum(entry.file_size for entry in entries) > MAX_CONTENT:
            raise InstallError("Website repository content exceeds its bounds")
        prefix = entries[0].filename.split("/", 1)[0]
        for entry in entries:
            parts = entry.filename.rstrip("/").split("/")
            if (entry.orig_filename != entry.filename or parts[0] != prefix
                    or any(part in ("", ".", "..") or "\\" in part for part in parts)):
                raise InstallError("Website archive contains an invalid path")
            directory = entry.is_dir()
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG):
                raise InstallError("Website archive contains a nonregular file")
            if len(parts) == 1 and not directory:
                raise InstallError("Website archive has no top-level directory")
            if len(parts) == 1 or any(part.startswith(".") for part in parts[1:]):
                continue
            target = destination.joinpath(*parts[1:])
            if directory:
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
