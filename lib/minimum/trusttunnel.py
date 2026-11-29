"""HTON-owned TrustTunnel server artifacts and protected client profiles."""
from __future__ import annotations

import io
import json
from pathlib import PurePosixPath
import re
import secrets
import tarfile
from urllib.request import urlopen

import clients
from storage import InstallError, digest

ROLE = "trusttunnel"
VERSION = "1.3.1"
DEFAULT_PORT = 10443
TRANSPORTS = ("http2", "http3")
RELEASES = {
    "x86_64": "29fd330eafab37eb8ab668dcbd57aa8f99b46e26b268e5dc9b416a483fadca97",
    "aarch64": "b82795893d50ea1ffe92fe5712d14282a024e87ee968cca25afdc4cb0aae6238",
}
MAX_RELEASE = 32 * 1024 * 1024
USER_FILE = "secrets/trusttunnel-users.json"
HEX_PASSWORD = re.compile(r"[0-9a-f]{64}")
AUTH_USER = re.compile(r"u-[0-9a-f]{32}")
BINARY_MOUNT = "/opt/trusttunnel/trusttunnel_endpoint"
RUNTIME = "/run/hton-trusttunnel"
RUN_TMPFS = RUNTIME + ":rw,nosuid,nodev,exec,mode=0700,size=33554432"


def _release_executable(archive, expected):
    if digest(archive) != expected:
        raise InstallError("TrustTunnel release archive differs from the pinned checksum")
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
            for member in package:
                if PurePosixPath(member.name).name != "trusttunnel_endpoint":
                    continue
                if member.isfile() and 0 < member.size <= MAX_RELEASE:
                    binary = package.extractfile(member).read()
                    if binary.startswith(b"\x7fELF"):
                        return binary
                break
    except (OSError, EOFError, tarfile.TarError):
        pass
    raise InstallError("TrustTunnel release is missing its regular Linux executable")


def prepare_release(work, architecture):
    expected = RELEASES.get(architecture)
    if expected is None:
        raise InstallError("TrustTunnel release is unavailable for this architecture")
    filename = f"trusttunnel-v{VERSION}-linux-{architecture}.tar.gz"
    cache = "releases/" + filename
    archive = work.read(cache, limit=MAX_RELEASE)
    if archive is None:
        url = f"https://github.com/TrustTunnel/TrustTunnel/releases/download/v{VERSION}/{filename}"
        try:
            with urlopen(url, timeout=30) as response:
                archive = response.read(MAX_RELEASE + 1)
        except OSError:
            raise InstallError("Could not download the pinned TrustTunnel endpoint") from None
        if len(archive) > MAX_RELEASE:
            raise InstallError("TrustTunnel release archive exceeds its size limit")
        binary = _release_executable(archive, expected)
        work.write(cache, archive)
    else:
        binary = _release_executable(archive, expected)
    checksum = digest(binary)
    path = "releases/trusttunnel-endpoint-" + checksum
    if work.read(path, limit=MAX_RELEASE) != binary:
        work.write(path, binary)
    return work.root / path, checksum


def credentials(work, names):
    saved = work.json(USER_FILE, default={})
    if not isinstance(saved, dict) or any(
        not isinstance(user, str) or not AUTH_USER.fullmatch(user)
        or not isinstance(password, str) or not HEX_PASSWORD.fullmatch(password)
        for user, password in saved.items()
    ):
        raise InstallError("Saved TrustTunnel credentials are invalid")
    updated = dict(saved)
    result = {}
    for name in names:
        user = "u-" + digest(name.encode())[:32]
        if user not in updated:
            updated[user] = secrets.token_hex(32)
        result[name] = (user, updated[user])
    if updated != saved:
        work.save(USER_FILE, updated)
    return result


def validate_client(authorization, transport):
    user, password = authorization
    if transport not in TRANSPORTS or not isinstance(user, str) or not AUTH_USER.fullmatch(user):
        raise InstallError("TrustTunnel client identity or transport is invalid")
    if not isinstance(password, str) or not HEX_PASSWORD.fullmatch(password):
        raise InstallError("TrustTunnel client secret is invalid")
    return user, password


def profile_name(name, transport):
    return f"trusttunnel-{transport}-{clients.share_name(name).removesuffix('.md')}.toml"


def client_profile(hostname, port, authorization, transport, display):
    user, password = validate_client(authorization, transport)
    return ("[endpoint]\n"
        f"hostname = {json.dumps(hostname, ensure_ascii=False)}\n"
        f"addresses = [{json.dumps(f'{hostname}:{port}', ensure_ascii=False)}]\n"
        "has_ipv6 = false\n"
        f"username = {json.dumps(user)}\n"
        f"password = {json.dumps(password)}\n"
        "skip_verification = false\n"
        f"upstream_protocol = {json.dumps(transport)}\n"
        f"name = {json.dumps(display, ensure_ascii=False)}\n").encode()


def artifacts(domain, port, users):
    return {
        "vpn.toml": (
            f'listen_address = "0.0.0.0:{port}"\n'
            "ipv6_available = false\n"
            "allow_private_network_connections = false\n"
            'credentials_file = "/etc/hton-trusttunnel/credentials.toml"\n\n'
            "[listen_protocols.http2]\n\n"
            "[listen_protocols.quic]\nenable_early_data = false\n"
        ).encode(),
        "hosts.toml": (
            "[[main_hosts]]\n"
            f"hostname = {json.dumps(domain)}\n"
            'cert_chain_path = "/certs/fullchain.pem"\n'
            'private_key_path = "/certs/key.pem"\n'
        ).encode(),
        "credentials.toml": "".join(
            f"[[client]]\nusername = {json.dumps(user)}\npassword = {json.dumps(password)}\n\n"
            for user, password in users.values()
        ).encode(),
    }


def container_arguments(checksum):
    # Store records are deliberately non-executable. Run a checksum-verified
    # copy in a per-container tmpfs, leaving the mount and rootfs read-only.
    return [
        "-ec",
        'printf "%s  %s\\n" "$1" "$2" | sha256sum -c --status; '
        'install -m 700 "$2" "$3"; '
        'exec "$3" /etc/hton-trusttunnel/vpn.toml /etc/hton-trusttunnel/hosts.toml',
        "trusttunnel", checksum, BINARY_MOUNT, RUNTIME + "/trusttunnel_endpoint",
    ]
