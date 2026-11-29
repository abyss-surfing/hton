"""HTON platform adapter for the optional Onomat private Unbound service."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import secrets
import socket
import struct
import sys
import time

import docker
from storage import InstallError, digest

ROLE = "unbound"
BIN = "/usr/local/unbound/unbound.d/sbin/"
CONFIG_DIR = "/etc/hton/current"
CONFIG = CONFIG_DIR + "/unbound.conf"
RUN_TMPFS = "/run:rw,nosuid,noexec,size=1048576"
SOURCE = Path(__file__).resolve().parents[2]


def resolve_pin(entry, *, allow_cached):
    reference = entry.get("reference")
    if not isinstance(reference, str) or not re.fullmatch(r"[^@]+@sha256:[0-9a-f]{64}", reference):
        raise InstallError("The Unbound image lock must declare a manifest digest")
    try:
        docker.command("image", "pull", "--quiet", reference, timeout=300)
    except docker.NativeError:
        if not allow_cached:
            raise
        try:
            return _image_id(reference)
        except docker.NativeError:
            pass
        # A docker save/load loses the reference digest. The reviewed amd64
        # image config digest still identifies the image and its root filesystem.
        cached = entry.get("inspectedAmd64ConfigDigest")
        if not isinstance(cached, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", cached):
            raise
        observed = docker.command("image", "inspect", "--format",
            "{{.Id}} {{.Architecture}}", cached).decode().strip()
        if observed != cached + " amd64":
            raise InstallError("The cached Unbound image differs from the reviewed image")
        return cached
    return _image_id(reference)


def _image_id(reference):
    observed = docker.command("image", "inspect", "--format", "{{.Id}}", reference).decode().strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", observed):
        raise InstallError("The Unbound image ID is invalid")
    return observed


def _anchor():
    try:
        lock = json.loads((SOURCE / "platform/etc/unbound/root-anchors.lock.json").read_bytes())
        key = "".join(". IN DS {keyTag} {algorithm} {digestType} {digest}\n".format(**record)
            for record in lock["records"]).encode("ascii")
        if not key or digest(key) != lock["rootKeySha256"]:
            raise ValueError
        return key
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise InstallError("The packaged Unbound root trust anchor is invalid") from error


def prepare(work, policy):
    path = SOURCE / "services/onomat/runtime/dns/python/dns.py"
    if not path.is_file():
        raise InstallError("Configured core.dns requires the optional Onomat DNS runtime")
    spec = importlib.util.spec_from_file_location("onomat_dns", path)
    renderer = importlib.util.module_from_spec(spec)
    # The renderer's dataclasses resolve their defining module at import time.
    sys.modules[spec.name] = renderer
    try:
        spec.loader.exec_module(renderer)
        planned = renderer.plan(policy)
        rendered = renderer.render(planned)
    finally:
        sys.modules.pop(spec.name)
    files = {"unbound.conf": rendered.config, "root.key": _anchor()}
    if planned.mode == "tls-forward":
        try:
            files["ca-certificates.crt"] = Path("/etc/ssl/certs/ca-certificates.crt").read_bytes()
        except OSError as error:
            raise InstallError("Authenticated DNS forwarding requires the host CA bundle") from error
    identity = digest(json.dumps({name: digest(data) for name, data in files.items()},
        sort_keys=True).encode())
    directory = "dns/" + identity
    paths = []
    for name, data in files.items():
        relative = directory + "/" + name
        previous = work.read(relative)
        if previous is None:
            work.write(relative, data)
        elif previous != data:
            raise InstallError("Immutable Unbound artifact differs from its admitted digest")
        paths.append(relative)
    return {"address": planned.address, "port": planned.port, "mode": planned.mode,
        "digest": identity, "mounts": [(work.root / directory, CONFIG_DIR)], "files": paths}


def probe(endpoint):
    """Check both transports with the built-in localhost record."""
    transaction = secrets.token_bytes(2)
    query = transaction + b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x09localhost\x00\x00\x01\x00\x01"
    target = (endpoint["address"], endpoint["port"])
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(0.5)
                client.connect(target)
                client.sendall(query)
                udp = client.recv(4096)
            with socket.create_connection(target, timeout=0.5) as client, client.makefile("rb") as stream:
                client.sendall(struct.pack("!H", len(query)) + query)
                length = stream.read(2)
                tcp = stream.read(int.from_bytes(length, "big"))
            if all(len(reply) >= 16 and reply[:2] == transaction
                    and reply[2] & 0x80 and not reply[3] & 0x0F and reply[6:8] == b"\x00\x01"
                    and reply.endswith(socket.inet_aton("127.0.0.1")) for reply in (udp, tcp)):
                return
        except OSError:
            pass
        time.sleep(0.15)
    raise InstallError("Private Unbound did not answer over UDP and TCP")
