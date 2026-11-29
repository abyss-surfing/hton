"""Run Hetaira's website reader with a single repository's private files."""

from getpass import getpass, GetPassWarning
import os
from pathlib import Path
import re
import socket
import stat
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
import warnings

import docker
from storage import InstallError, digest

CONTEXT = Path(__file__).resolve().with_name("website-reader")
ARCHIVE_LIMIT = 32 * 1024 * 1024
CREDENTIAL_FILES = {"username", "token", "known_hosts", "id_ed25519"}


def image():
    source = (CONTEXT / "Dockerfile").read_bytes() + (CONTEXT / "website-archive").read_bytes()
    tag = "hton/website-reader:" + digest(source)
    try:
        docker.command("image", "inspect", tag)
    except docker.NativeError:
        try:
            docker.command("build", "--tag", tag, str(CONTEXT), timeout=300)
        except docker.NativeError:
            try:
                docker.command("buildx", "version")
            except docker.NativeError:
                raise InstallError(
                    "Could not build the Hetaira website reader. Install a system-wide Docker Buildx plugin and retry."
                ) from None
            except OSError:
                pass
            raise InstallError(
                "Could not build the Hetaira website reader. Check Docker and package mirror access."
            ) from None
        except OSError:
            raise InstallError("Could not start Docker to build the Hetaira website reader.") from None
    return tag


def credential_directory(secrets, repository, *, create=False):
    """Find one protected directory using the exact validated Git remote."""
    path = secrets / "website" / digest(repository.encode("ascii"))
    for directory in (secrets, path.parent, path):
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        try:
            info = directory.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise InstallError("Website credentials require protected directories owned by the installer")
    for entry in path.iterdir():
        info = entry.lstat()
        if (entry.name not in CREDENTIAL_FILES or not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_size > 65536):
            raise InstallError("Invalid website credential file. Use regular mode 0600 files in the repository's credential directory.")
    return path


def run_archive(tag, repository, credentials):
    name = "hton-website-" + uuid4().hex
    uid, gid = os.geteuid(), os.getegid()
    command = [
        "run", "--rm", "--name", name, "--pull=never", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--pids-limit=64", "--memory=384m",
        "--user", f"{uid}:{gid}", "--tmpfs",
        f"/tmp:rw,nosuid,nodev,noexec,size=256m,mode=0700,uid={uid},gid={gid}",
    ]
    if credentials is not None:
        command += ["--mount", f"type=bind,src={credentials},dst=/credentials,readonly"]
    try:
        return docker.command(*command, tag, repository, timeout=195, limit=ARCHIVE_LIMIT)
    except docker.NativeError as error:
        if error.code not in {2, 3, 4, 5, 6, 7}:
            try:
                docker.command("container", "rm", "-f", name)
            except docker.NativeError:
                pass
        raise


def save_private(path, data):
    from secrets_store import _private_write

    _private_write(path, data)


def ssh_program(program, *args):
    try:
        return docker.run([f"/usr/bin/{program}", *args], timeout=20, limit=65536)
    except (OSError, docker.NativeError):
        raise InstallError(f"Website SSH setup could not run {program}. Check OpenSSH and the repository connection.") from None


def trust_host(remote, directory, ask):
    host = remote.hostname
    port = str(remote.port or 22)
    known_hosts = ssh_program("ssh-keyscan", "-T", "5", "-p", port, "-t", "ed25519,ecdsa,rsa", host)
    with TemporaryDirectory() as temporary:
        scanned = Path(temporary) / "known_hosts"
        scanned.write_bytes(known_hosts)
        fingerprints = ssh_program("ssh-keygen", "-lf", str(scanned)).decode("ascii")
    print("SSH host fingerprints for " + host + " port " + port + "\n" + fingerprints, file=sys.stderr)
    if ask("Verify these fingerprints with the repository host. Trust them for this repository? [y/N]").casefold() not in ("y", "yes"):
        raise InstallError("Website SSH host key was not confirmed")
    known = directory / "known_hosts"
    existing = known.read_bytes() if known.exists() else b""
    save_private(known, existing + b"\n" + known_hosts)


REGISTRATION_SOCKET = "/run/hetaira/website.sock"


def github_repository(remote):
    if (remote.scheme == "ssh" and remote.hostname == "github.com"
            and remote.username == "git" and remote.port in (None, 22)):
        slug = remote.path[1:].removesuffix(".git")
        if re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}", slug):
            return slug
    return None


def register_key(slug, public_key):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as channel:
            channel.settimeout(30)
            channel.connect(REGISTRATION_SOCKET)
            channel.sendall(f"read-only\t{slug}\t{public_key}\n".encode("ascii"))
            with channel.makefile("rb") as response:
                return response.readline(4) == b"ok\n"
    except OSError:
        return False


def setup_ssh_key(directory, remote, ask):
    key = directory / "id_ed25519"
    if not key.exists():
        if ask is None or ask("Generate a website SSH deploy key? [y/N]").casefold() not in ("y", "yes"):
            raise InstallError("Website SSH deploy key setup was declined")
        with TemporaryDirectory() as temporary:
            generated = Path(temporary) / "key"
            ssh_program("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "hton-website", "-f", str(generated))
            save_private(key, generated.read_bytes())
    fields = ssh_program("ssh-keygen", "-y", "-f", str(key)).split()
    if len(fields) < 2 or fields[0] != b"ssh-ed25519":
        raise InstallError("Expected an Ed25519 website deploy key")
    public_key = b" ".join(fields[:2]).decode("ascii")
    slug = github_repository(remote)
    if slug and register_key(slug, public_key):
        return
    if ask is None:
        raise InstallError("Website repository access denied. Configure read access and retry.")
    if slug:
        print(f"https://github.com/{slug}/settings/keys", file=sys.stderr)
    print("Register this public key as a read-only deploy key for the website repository.\n" + public_key, file=sys.stderr)
    if ask("Retry after registering the key? [y/N]").casefold() not in ("y", "yes"):
        raise InstallError("Website SSH repository access was not authorized")


def setup_https(directory):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            username = getpass("Website repository username: ")
            token = getpass("Website repository read token: ")
    except (EOFError, OSError, GetPassWarning):
        raise InstallError("A private terminal is required to enter website read credentials") from None
    values = {"username": username.encode(), "token": token.encode()}
    if any(not re.fullmatch(rb"[^\x00-\x20\x7f]{1,4096}", value) for value in values.values()):
        raise InstallError("Enter a repository username and read token without whitespace")
    for name, value in values.items():
        save_private(directory / name, value + b"\n")


def archive(repository, remote, secrets, ask=None):
    """Resolve and archive HEAD, retrying only after explicit authorization."""
    try:
        tag = image()
        credentials = credential_directory(secrets, repository)
        attempted = set()
        while True:
            try:
                return run_archive(tag, repository, credentials)
            except docker.NativeError as error:
                code = error.code
                if code == 6:
                    message = "Website SSH host key is unknown. Verify the host and add its key to the repository's known_hosts file."
                elif code == 3:
                    message = "Website repository access denied. Configure repository-scoped read credentials and retry."
                elif code == 4:
                    raise InstallError("Could not resolve website repository HEAD. Check the repository URL and network connection.") from None
                elif code == 7:
                    raise InstallError("Website SSH host key verification failed. Verify the saved host key before retrying.") from None
                elif code == 5:
                    raise InstallError("Could not fetch or archive website repository HEAD. Check the repository and archive size.") from None
                else:
                    raise InstallError("Hetaira website reader failed. Check Docker and the validated repository URL.") from None
                saved_key = (code == 3 and github_repository(remote) and credentials is not None
                             and (credentials / "id_ed25519").is_file())
                if code in attempted or (ask is None and not saved_key):
                    raise InstallError(message) from None
            attempted.add(code)
            print(message, file=sys.stderr)
            credentials = credential_directory(secrets, repository, create=True)
            if code == 6:
                trust_host(remote, credentials, ask)
            elif remote.scheme == "ssh":
                setup_ssh_key(credentials, remote, ask)
            else:
                setup_https(credentials)
    except OSError:
        raise InstallError("Website reader or its repository credential directory could not be accessed") from None
