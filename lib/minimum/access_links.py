"""Pure typed guest export encoding shared by inventory and client-page owners."""
from __future__ import annotations

import json
from ipaddress import ip_address
from urllib.parse import quote

import configuration
import protocols
import trusttunnel
from storage import InstallError

_FORBIDDEN_MARKERS = (
    "privatekey", "private_key", "sshprivatekey", "ssh-", "password",
    "rootpassword", "adminvpn", "serverprivatekey", "apikey", "apipassword",
    "sudoers", "-----begin",
)


class IncompatibleExport(InstallError):
    """A requested export is not a guest-safe artifact; no secret bytes escape."""


def _reject_admin_bytes(payload: bytes) -> None:
    lowered = payload.lower()
    for marker in _FORBIDDEN_MARKERS:
        if marker.encode() in lowered:
            raise IncompatibleExport("admin or secret fields are not permitted in a guest export")


def _require_guest(request) -> None:
    kind = request.get("kind")
    if kind != "guest":
        raise IncompatibleExport("only guest artifacts can be encoded for the client page")


def _host(request) -> str:
    try:
        return configuration.canonical_name(request.get("host"))
    except configuration.ConfigError as error:
        raise IncompatibleExport("export host is invalid") from error


def encode_native_binding(contract, binding, backends, credential) -> bytes:
    """Render one native client artifact from a validated public binding.

    The caller supplies the selected binding from an accepted Triodos
    snapshot and the corresponding Onomat backend allowlist. The credential owner
    labels its material with the backend ID and identity digest. This codec
    has no access to the routing configuration or credential store.
    """
    if contract != "triodos-bindings/1":
        raise IncompatibleExport("unsupported native binding contract")
    backend_id = binding.get("target", {}).get("backendId")
    backend = backends.get(backend_id, {})
    identity = backend.get("identityDigest")
    if (
        not backend_id
        or backend_id != credential.get("backendId")
        or not identity
        or identity != credential.get("identityDigest")
    ):
        raise IncompatibleExport("native binding credential identity mismatch")

    transport = binding.get("transport")
    protocol = backend.get("protocolId")
    if transport != backend.get("transport") or protocol != credential.get("protocolId"):
        raise IncompatibleExport("native binding protocol mismatch")
    port = binding.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise IncompatibleExport("native binding port is invalid")
    try:
        address = ip_address(binding.get("address"))
    except ValueError as error:
        raise IncompatibleExport("native binding address is invalid") from error
    if (
        address.is_unspecified or address.is_multicast
        or getattr(address, "scope_id", None) is not None
        or getattr(address, "ipv4_mapped", None) is not None
    ):
        raise IncompatibleExport("native binding address is invalid")
    selector = binding.get("selector")

    if transport == "tcp" and protocol == "reality":
        from managed_amnezia import vless_link

        if not selector or selector.get("kind") != "sni":
            raise IncompatibleExport("native REALITY binding requires exact SNI")
        name = selector.get("name")
        if not name or name not in backend.get("sni", ()):
            raise IncompatibleExport("native REALITY binding SNI is unauthorized")
        host = _host({"host": name})
        if host != name:
            raise IncompatibleExport("native REALITY binding SNI is not canonical")
        endpoint = f"[{address}]" if address.version == 6 else str(address)
        link = vless_link(credential["uuid"], endpoint, credential["label"],
            credential["publicKey"], credential["shortId"], port, sni=host)
        return (link + "\n").encode()

    if transport == "udp" and protocol == "amneziawg" and selector is None:
        payload = protocols.awg_client_config(credential["material"],
            credential["peer"], str(address), port)
        return protocols.awg_client_text(payload)

    raise IncompatibleExport("native binding protocol is unsupported")


def encode(request) -> list:
    """Encode one typed guest request into protected artifact bytes.

    The request is discriminated by ``kind``: only ``guest`` is accepted. A
    caller-supplied native payload is passed through only after a secret/admin
    marker scan; the codec never invents a full-access envelope.
    """
    if not isinstance(request, dict):
        raise IncompatibleExport("export request must be a mapping")
    _require_guest(request)
    protocol = request.get("protocol")
    credential_id = str(request.get("credentialId") or "guest")
    display = str(request.get("displayName") or credential_id)
    host = _host(request)
    artifacts = []
    if protocol == "outline-wss":
        secret = request.get("secret")
        tcp_path = request.get("tcpPath")
        udp_path = request.get("udpPath")
        if not isinstance(secret, str) or not secret:
            raise IncompatibleExport("outline export has no key")
        if not isinstance(tcp_path, str) or not isinstance(udp_path, str):
            raise IncompatibleExport("outline export has no configured paths")
        content = protocols.outline_key(host,
            {"tcpPath": tcp_path, "udpPath": udp_path, "secret": secret},
            secret=secret, name=display)
        artifacts.append({"name": "share/outline-" + credential_id + ".yaml",
            "content": content, "credentialId": credential_id, "protocol": protocol})
    elif protocol == "mtproto":
        secret = request.get("secret")
        if not isinstance(secret, str) or not secret:
            raise IncompatibleExport("mtproto export has no secret")
        port = request.get("port", 443)
        if type(port) is not int or not 1 <= port <= 65535:
            raise IncompatibleExport("mtproto export port is invalid")
        link = ("tg://proxy?server=" + host + "&port=" + str(port)
            + "&secret=" + quote(secret))
        artifacts.append({"name": "share/mtproto-" + credential_id + ".txt",
            "content": (link + "\n").encode(), "credentialId": credential_id,
            "protocol": protocol})
    elif protocol == "hysteria":
        password = request.get("secret")
        if not isinstance(password, str) or not password:
            raise IncompatibleExport("hysteria export has no password")
        port = request.get("port", 443)
        if type(port) is not int or not 1 <= port <= 65535:
            raise IncompatibleExport("hysteria export port is invalid")
        link = ("hysteria2://" + quote(password) + "@" + host + ":" + str(port)
            + "/?sni=" + host + "#" + quote(display))
        artifacts.append({"name": "share/hysteria-" + credential_id + ".txt",
            "content": (link + "\n").encode(), "credentialId": credential_id,
            "protocol": protocol})
    elif protocol == "amneziawg":
        payload = request.get("payload")
        content = protocols.awg_client_text(payload)
        identity = credential_id[len("amneziawg-"):] \
            if credential_id.startswith("amneziawg-") else credential_id
        artifacts.append({"name": "share/amneziawg-" + identity + ".conf",
            "content": content, "credentialId": credential_id, "protocol": protocol})
    elif protocol == trusttunnel.ROLE:
        port = request.get("port")
        if type(port) is not int or not 1024 <= port <= 65535:
            raise IncompatibleExport("TrustTunnel export port is invalid")
        name = request.get("clientName")
        if not isinstance(name, str) or not name:
            raise IncompatibleExport("TrustTunnel export requires a client identity")
        try:
            content = trusttunnel.client_profile(host, port,
                (request.get("username"), request.get("secret")),
                request.get("transport"), display)
        except InstallError as error:
            raise IncompatibleExport(str(error)) from error
        artifacts.append({"name": "share/" + trusttunnel.profile_name(name, request["transport"]),
            "content": content,
            "credentialId": credential_id, "protocol": protocol})
    elif protocol in ("amnezia", "vless"):
        payload = request.get("payload")
        if payload is None:
            raise IncompatibleExport("native client export requires an accepted payload")
        if isinstance(payload, str):
            payload = payload.encode()
        if not isinstance(payload, (bytes, bytearray)):
            raise IncompatibleExport("native client export payload has an invalid type")
        payload = bytes(payload)
        _reject_admin_bytes(payload)
        artifacts.append({"name": "share/" + protocol + "-" + credential_id + ".vpn",
            "content": payload, "credentialId": credential_id, "protocol": protocol})
    else:
        raise IncompatibleExport("unsupported export protocol")
    return artifacts
