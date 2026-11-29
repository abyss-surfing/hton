"""Client-only inventory snapshot and static bearer page rendering."""
from __future__ import annotations

import base64
import datetime
import hashlib
import html
import json
import re
import secrets
import struct
import zlib
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlsplit

import profile_naming
import qrcodegen
from storage import InstallError, digest

MAX_ENTRIES = 256
MAX_BYTES = 1024 * 1024
SUBSCRIPTION_PREFIX = "/subscriptions/"
SUBSCRIPTION_TOKEN = r"[A-Za-z0-9_-]{32}"
_SUBSCRIPTION_STATE = "subscription-tokens.json"
_SUBSCRIPTION_APPS = {"Incy": "incy://import/", "Happ": "happ://add/"}
KEY_EXTENSIONS = {
    "amnezia": "vpn",
    "amneziawg": "conf",
    "hysteria": "hy2",
    "mtproto": "txt",
    "outline-wss": "yaml",
    "trusttunnel": "toml",
    "vless": "vless",
    "vless-wss": "vless",
}
RESERVED_PATHS = {"admin", "api", "acme", "share", "vpn", ".well-known"}

_SHARE_SCRIPT = r"""document.querySelectorAll('a[download]').forEach((link) => {
    const encoded = link.getAttribute('href').split(',')[1];
    const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
    link._shareContent = new TextDecoder().decode(bytes).replace(/\r?\n/g, '\r\n');
    if (typeof Blob === 'function' && URL.createObjectURL) {
        const url = URL.createObjectURL(new Blob([bytes], {type: 'application/octet-stream'}));
        link.href = url;
        window.addEventListener('pagehide', (event) => {
            if (!event.persisted) URL.revokeObjectURL(url);
        }, {once: true});
    }
    if (!navigator.share || !navigator.canShare || typeof File !== 'function') return;
    const data = {files: [new File([bytes], link.download, {type: 'application/octet-stream'})]};
    if (!navigator.canShare(data)) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = 'Share file';
    button.addEventListener('click', async () => {
        try {
            await navigator.share(data);
        } catch (error) {
            if (error.name !== 'AbortError') link.click();
        }
    });
    link.after(' ', button);
});
document.querySelectorAll('.send-email').forEach((button) => {
    const group = button.closest('tbody');
    const status = group.querySelector('.mail-status');
    const inputs = group.querySelectorAll('.mail-option input');
    const update = () => {
        button.disabled = !Array.from(inputs).some((input) => input.checked);
    };
    inputs.forEach((input) => input.addEventListener('change', update));
    update();
    button.addEventListener('click', () => {
        const recipient = group.querySelector('.mail-recipient');
        const address = recipient ? encodeURIComponent(recipient.value).replace('%40', '@') : '';
        const rows = group.querySelectorAll('.credential');
        const items = [];
        inputs.forEach((input) => {
            if (!input.checked) return;
            const row = rows[Number(input.dataset.credentialIndex)];
            const link = row && row.querySelector('a[download]');
            if (link && typeof link._shareContent === 'string')
                items.push({name: link.download, content: link._shareContent});
        });
        if (!items.length) {
            if (status) status.textContent = 'Select at least one credential';
            return;
        }
        if (status) status.textContent = '';
        const subject = encodeURIComponent(items.map((item) => item.name).join(', '));
        const body = encodeURIComponent(items.map((item) => item.name + '\r\n' + item.content).join('\r\n\r\n'));
        window.location.href = 'mailto:' + address + '?subject=' + subject + '&body=' + body;
    });
});
document.querySelectorAll('a[data-import]').forEach((link) => {
    link.href = link.dataset.import + link.href;
});
document.querySelectorAll('.client-toggle').forEach((button) => {
    const rows = button.closest('tbody').querySelectorAll('.credential');
    button.addEventListener('click', () => {
        const expanded = button.getAttribute('aria-expanded') === 'true';
        button.setAttribute('aria-expanded', String(!expanded));
        rows.forEach((row) => { row.hidden = expanded; });
    });
});
document.querySelectorAll('.copy-key').forEach((button) => {
    const status = button.nextElementSibling;
    button.addEventListener('click', async () => {
        try {
            await navigator.clipboard.writeText(button.textContent);
            status.textContent = 'Copied';
        } catch {
            const range = document.createRange();
            range.selectNodeContents(button);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            status.textContent = 'Copy the selected key manually';
        }
    });
});
"""
_SHARE_HASH = base64.b64encode(hashlib.sha256(_SHARE_SCRIPT.encode()).digest()).decode()

_QR_ICON = (
    '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" focusable="false">'
    '<g fill="none" stroke="currentColor" stroke-width="2">'
    '<rect x="3" y="3" width="6" height="6"/><rect x="15" y="3" width="6" height="6"/>'
    '<rect x="3" y="15" width="6" height="6"/></g>'
    '<path fill="currentColor" d="M13 13h3v3h-3zM18 13h3v3h-3zM13 18h3v3h-3zM18 18h3v3h-3z"/></svg>'
)

HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; img-src data:; frame-ancestors 'none'; "
        f"base-uri 'none'; form-action 'none'; script-src 'sha256-{_SHARE_HASH}'; "
        "style-src 'unsafe-inline'",
}

_PAGE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,63}$")
_FORBIDDEN_KEYS = {
    "privateKey", "private_key", "sshPrivateKey", "password", "rootPassword",
    "adminVpn", "serverPrivateKey", "apiKey", "apiPassword", "sudoers",
}
_ACTIVE = "active"
_MAIL_DEFAULT_PROTOCOLS = {"vless", "amneziawg", "vless-wss"}
_ROW_PROTOCOL_LABELS = {
    "vless": "VLESS · Direct",
    "vless-wss": "VLESS · Cloudflare (WSS)",
    "amneziawg": "AmneziaWG · Direct",
}


class ClientPageError(InstallError):
    """A bounded client-page error; secret paths and payload bytes never enter it."""


@dataclass(frozen=True)
class ClientPagePlan:
    enabled: bool
    path: str = ""
    route_id: str = ""
    coverage: str = "complete"
    refresh_seconds: int = 60
    missing: tuple = ()
    domain_aliases: dict[str, str] = field(default_factory=dict)
    name_template: str | None = None
    server_name: str = "hton"
    emails: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ClientPageArtifact:
    html: bytes
    digest: str
    headers: dict = field(default_factory=lambda: dict(HEADERS))


def _field(value, name, default=None):
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _valid_path(path: str) -> bool:
    return bool(path) and bool(_PAGE_SEGMENT.match(path)) and path not in (".", "..")


def generate_path() -> str:
    """Return a CSPRNG secret path with at least 128 bits of entropy."""
    while True:
        value = secrets.token_urlsafe(24)
        if _valid_path(value) and value not in RESERVED_PATHS:
            return value


def _is_forbidden(entry) -> bool:
    if _field(entry, "kind") == "admin":
        return True
    for key in _field(entry, "fields", ()) or ():
        if str(key) in _FORBIDDEN_KEYS:
            return True
    payload = _field(entry, "payload")
    if isinstance(payload, str):
        lowered = payload.lower()
        if "private key" in lowered or "-----begin" in lowered or "ssh-" in lowered:
            return True
    return False


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _qr_png(content: str) -> str:
    """Return a compact base64 PNG QR for the exact client payload."""
    try:
        code = qrcodegen.QrCode.encode_binary(
            content.encode("utf-8"), qrcodegen.QrCode.Ecc.MEDIUM)
    except (qrcodegen.DataTooLongError, ValueError):
        return ""
    size = code.get_size()
    border = 4
    span = size + border * 2
    stride = (span + 7) // 8
    rows = []
    for y in range(span):
        row = bytearray(b"\xff" * stride)
        if border <= y < border + size:
            for x in range(border, border + size):
                if code.get_module(x - border, y - border):
                    row[x >> 3] &= ~(0x80 >> (x & 7))
        rows.append(b"\x00" + row)
    header = struct.pack(">IIBBBBB", span, span, 1, 0, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", header)
           + _png_chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
           + _png_chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii")


def _qr_details(content: str) -> str:
    encoded = _qr_png(content)
    if not encoded:
        return ""
    return (
        '<details class="qr"><summary title="Show QR code" aria-label="Show QR code">'
        + _QR_ICON + '</summary><div class="qr-box"><img class="qr-code" '
        + 'src="data:image/png;base64,' + encoded + '" alt="QR code"></div></details>')


def plan(page_settings, inventory, host_policy=None, reserved_paths=()) -> ClientPagePlan:
    """Pure plan from validated settings and a typed client inventory."""
    path = _field(page_settings, "path", "")
    if not path:
        return ClientPagePlan(False)
    if not isinstance(path, str) or not _valid_path(path):
        raise ClientPageError("invalidPath: the page path is not a single safe segment")
    if path in RESERVED_PATHS:
        raise ClientPageError("pathConflict: the page path collides with a reserved route")
    for reserved in reserved_paths:
        if path.casefold() == str(reserved).casefold():
            raise ClientPageError("pathConflict: the page path collides with a published route")
    refresh = _field(page_settings, "refresh_seconds", _field(page_settings, "refreshSeconds", 60))
    if type(refresh) is not int or not 10 <= refresh <= 3600:
        raise ClientPageError("invalidPath: refreshSeconds is out of range")
    entries = list(inventory or ())
    missing = []
    active = 0
    for entry in entries:
        if _is_forbidden(entry):
            raise ClientPageError("forbiddenCredential: an admin or secret payload cannot be published")
        if _field(entry, "status") != _ACTIVE or _field(entry, "payload") is None:
            missing.append(str(_field(entry, "credentialId", "unknown")))
        else:
            active += 1
    coverage = "complete" if active == len(entries) and entries else ("empty" if not entries else "partial")
    if len(entries) > MAX_ENTRIES:
        raise ClientPageError("clientCoverageIncomplete: too many inventory entries")
    return ClientPagePlan(True, path, digest(path.encode())[:16], coverage,
        refresh, tuple(missing), _field(page_settings, "domain_aliases", {}),
        _field(page_settings, "name_template"), _field(page_settings, "server_name", "hton"),
        _field(page_settings, "emails", {}))


def entry_name(plan_value, entry):
    client = _field(entry, "clientName") or _field(entry, "displayName")
    credential = _field(entry, "credentialId")
    protocol = _field(entry, "protocol")
    transport = _field(entry, "transport")
    if protocol == "trusttunnel" and transport in ("http2", "http3"):
        protocol = protocol + "-" + transport
    legacy = _field(entry, "keyLabel")
    if legacy and plan_value.name_template is None:
        label = _field(entry, "displayName") or client or credential
        return (profile_naming.legacy_filename_stem(legacy, label, protocol),
                legacy + "-Cloudflare" if protocol == "vless-wss" else legacy)
    variables = profile_naming.template_variables(_field(entry, "siteHost"),
        plan_value.domain_aliases, plan_value.server_name, protocol, client or credential, credential)
    name = profile_naming.profile_name(plan_value.name_template or profile_naming.DEFAULT_TEMPLATE, variables)
    if protocol == "vless-wss" and "vless-wss" not in name:
        name += "-Cloudflare"
    return name, name


def named_payload(plan_value, entry, payload, name):
    if _field(entry, "protocol") == "trusttunnel":
        return re.sub(r"^name[ \t]*=[^\r\n]*", lambda _: "name = " + json.dumps(name, ensure_ascii=False),
                      payload, count=1, flags=re.MULTILINE)
    prefixes = ("vless://", "hysteria2://", "hy2://")
    if _field(entry, "keyLabel") and plan_value.name_template is None:
        prefixes += ("ss://",)
    link = payload.rstrip("\r\n")
    if link.startswith(prefixes) and link.splitlines() == [link]:
        return link.split("#", 1)[0] + "#" + quote(name, safe="") + payload[len(link):]
    return payload


def _recipient_selector(addresses):
    if not addresses:
        return ""
    options = "".join("<option>" + html.escape(address) + "</option>" for address in addresses)
    return '<label>Email recipient <select class="mail-recipient">' + options + "</select></label>"


def _mail_controls(rows, addresses):
    options = []
    for index, (protocol, label, _) in enumerate(rows):
        checked = " checked" if protocol in _MAIL_DEFAULT_PROTOCOLS else ""
        options.append(
            '<label class="mail-option"><input type="checkbox" data-credential-index="'
            + str(index) + '"' + checked + "> " + html.escape(str(label)) + "</label>")
    return (
        '<div class="mail-controls">' + _recipient_selector(addresses)
        + '<span class="mail-options">' + "".join(options) + "</span>"
        + '<button type="button" class="send-email">Email VPN</button>'
        + '<span class="mail-status" role="status"></span></div>')


def render(plan_value: ClientPagePlan, inventory, subscriptions=None) -> ClientPageArtifact:
    """Return escaped, bounded HTML plus its digest and privacy headers."""
    if not plan_value.enabled:
        raise ClientPageError("the client page is disabled")
    entries = [entry for entry in (inventory or ())
        if _field(entry, "status") == _ACTIVE and _field(entry, "payload") is not None]
    if any(_is_forbidden(entry) for entry in entries):
        raise ClientPageError("forbiddenCredential: an admin payload reached rendering")
    entries = entries[:MAX_ENTRIES]
    users = {}
    shared_rows = []
    subscriptions = subscriptions or {}
    for entry in entries:
        label = str(_field(entry, "displayName") or _field(entry, "credentialId") or "client")
        protocol = _field(entry, "protocol") or "vpn"
        transport = _field(entry, "transport")
        row_protocol = protocol + " " + transport if transport in ("http2", "http3") else protocol
        row_protocol = _ROW_PROTOCOL_LABELS.get(protocol, row_protocol)
        payload = _field(entry, "payload")
        if isinstance(payload, (bytes, bytearray)):
            payload = bytes(payload).decode("utf-8", "replace")
        filename, import_name = entry_name(plan_value, entry)
        content = named_payload(plan_value, entry, str(payload), import_name)
        key = "—"
        if content.startswith(("ss://", "vless://")) and content.splitlines() == [content]:
            key = ('<button type="button" class="copy-key" title="Copy key" '
                   'aria-label="Copy key">' + html.escape(content)
                   + '</button><span class="copy-status" role="status"></span>')
        elif protocol != "amneziawg":
            key = "<pre>" + html.escape(content) + "</pre>"
        download = "—"
        if protocol in KEY_EXTENSIONS:
            encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
            extension = KEY_EXTENSIONS[protocol]
            download = (
                '<a download="' + html.escape(filename) + f'.{extension}" '
                'href="data:application/octet-stream;base64,'
                + encoded + f'">Download .{extension}</a>')
        imports = []
        if subscriptions:
            for app, scheme in _SUBSCRIPTION_APPS.items():
                token = subscriptions.get((protocol, _field(entry, "credentialId"), app))
                if token:
                    path = SUBSCRIPTION_PREFIX + token + ".txt"
                    imports.append(
                        f'<div><a data-import="{scheme}" href="{path}">Open in {app}</a>'
                        f' · <a href="{path}">{app} subscription URL</a></div>')
        qr = _qr_details(content) or "—"
        row = (
            '<tr class="credential" hidden><th scope="row">' + html.escape(str(row_protocol))
            + "</th><td>" + key + "</td><td>" + download + "</td><td>" + qr
            + "</td><td>" + ("".join(imports) or "—") + "</td></tr>")
        if _field(entry, "shared"):
            shared_rows.append((label, protocol, row_protocol, row))
        else:
            identity = _field(entry, "clientName") or label
            users.setdefault(identity, (label, []))[1].append((protocol, row_protocol, row))
    if users:
        shared = [(protocol, row_protocol, row)
                  for _, protocol, row_protocol, row in shared_rows]
        for _, rows in users.values():
            rows.extend(shared)
    else:
        for label, protocol, row_protocol, row in shared_rows:
            users.setdefault(label, (label, []))[1].append((protocol, row_protocol, row))
    emails = _field(plan_value, "emails", {})
    groups = [
        '<tbody><tr class="client"><th scope="rowgroup" colspan="5">'
        '<button type="button" class="client-toggle" aria-expanded="false">'
        + html.escape(label) + "</button>"
        + _mail_controls(rows, emails.get(identity, ()))
        + "</th></tr>" + "".join(row for _, _, row in rows) + "</tbody>"
        for identity, (label, rows) in sorted(users.items(), key=lambda item: item[1][0].casefold())
    ]
    document = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"robots\" content=\"noindex,nofollow,noarchive\">"
        "<meta name=\"referrer\" content=\"no-referrer\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Client access</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:clamp(.75rem,3vw,2rem);color:#111}"
        ".table-wrap{overflow:auto}table{width:100%;border-collapse:collapse}"
        "th,td{text-align:left;vertical-align:top;padding:.5rem;border-bottom:1px solid #ddd}"
        ".client th{padding:0;background:#f4f4f4}.client-toggle{width:100%;text-align:left;"
        "font:inherit;padding:.65rem;border:0;background:transparent;cursor:pointer}"
        ".client-toggle::before{content:'▸';display:inline-block;margin-right:.5rem}"
        ".client-toggle[aria-expanded=true]::before{transform:rotate(90deg)}"
        "pre{margin:0;max-width:40ch;white-space:pre-wrap;overflow-wrap:anywhere;"
        "background:#f4f4f4;padding:.5rem}"
        ".copy-key{display:block;width:min(34ch,55vw);overflow:hidden;text-overflow:ellipsis;"
        "white-space:nowrap;font-family:monospace;text-align:left;cursor:copy;border:1px solid #a6bdc9;"
        "background:#f4f9fc;padding:.6rem;border-radius:.5rem;color:#16405b}"
        ".copy-key::before{display:block;margin-bottom:.3rem;content:attr(aria-label);font:600 .92rem system-ui;color:#075b86;word-break:normal}"
        ".copy-key:hover{background:#e2f2fc}.copy-key:focus-visible{outline:3px solid #1678b5}"
        ".route-help{max-width:65ch;background:#edf7f6;padding:.8rem;border-left:4px solid #08786d}"
        ".mail-controls{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center;"
        "padding:.35rem .65rem .65rem}"
        ".mail-options{display:flex;flex-wrap:wrap;gap:.35rem .75rem}"
        ".mail-option{display:inline-flex;align-items:center;gap:.25rem;font-size:.9rem}"
        ".mail-status{font-size:.85rem}"
        ".copy-status{display:block;font-size:.85rem}"
        ".qr{margin:.5rem 0}.qr>summary{display:inline-flex;align-items:center;cursor:pointer;"
        "list-style:none;padding:.15rem .35rem;border:1px solid #bbb;border-radius:.25rem;background:#fafafa}"
        ".qr>summary::-webkit-details-marker{display:none}.qr>summary:hover{background:#eee}"
        ".qr-box{margin-top:.5rem;padding:.5rem;background:#fff;border:1px solid #bbb;"
        "border-radius:.25rem;display:inline-block;max-width:100%}"
        ".qr-code{display:block;width:min(320px,80vw);height:auto;image-rendering:pixelated}"
        "@media(max-width:760px){table,tbody,.client,.client th{display:block}thead{display:none}"
        ".credential:not([hidden]){display:grid;grid-template-columns:1fr auto;padding:.6rem 0;"
        "border-bottom:1px solid #c7d6de}.credential>*{border:0;padding:.3rem;min-width:0}"
        ".credential th,.credential td:first-of-type,.credential td:last-child{grid-column:1/-1}"
        ".credential td:has(details[open]){grid-column:1/-1}"
        ".copy-key{width:100%}.credential a{overflow-wrap:anywhere}.qr{margin:0}}</style>"
        "</head><body><h1>Client access</h1>"
        "<p>Coverage: " + html.escape(plan_value.coverage)
        + ". Generated: " + html.escape(datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        + "</p>"
        + ('<p class="route-help"><strong>Using VLESS?</strong> If Direct fails, copy the Cloudflare '
           '(WSS) key and import it as a new profile. Keep your direct profile.</p>'
           if any(_field(e, "protocol") == "vless-wss" for e in entries) else "")
        + '<div class="table-wrap"><table>'
        "<thead><tr><th scope=\"col\">User / Protocol</th><th scope=\"col\">Key</th>"
        "<th scope=\"col\">File</th><th scope=\"col\">QR</th>"
        "<th scope=\"col\">Subscriptions</th></tr></thead>"
        + "".join(groups) + "</table></div><script>" + _SHARE_SCRIPT
        + "</script></body></html>").encode()
    if len(document) > MAX_BYTES:
        raise ClientPageError("clientCoverageIncomplete: rendered page exceeds its byte bound")
    return ClientPageArtifact(document, digest(document), dict(HEADERS))


def refresh(page_settings, inventory, store, save=None) -> dict:
    """Reconcile the accepted snapshot to the current inventory or withdraw it."""
    with store.lock("subscription-refresh.lock"):
        return _refresh(page_settings, inventory, store, save)


def _subscription_credentials(plan_value, inventory):
    candidates = []
    for entry in inventory:
        payload = _field(entry, "payload")
        identifier = _field(entry, "credentialId")
        protocol = _field(entry, "protocol")
        if (_field(entry, "status") != _ACTIVE
                or not isinstance(identifier, str) or not identifier
                or not isinstance(payload, str)):
            continue
        if protocol == "amneziawg" and payload.startswith("[Interface]"):
            interface = payload.split("[Peer]", 1)[0]
            key = re.search(r"^PrivateKey[ \t]*=[ \t]*([^\s#]+)", interface, re.MULTILINE)
            if not key:
                continue
            auth = key[1]
            apps = ("Incy",)
        elif len(payload.splitlines()) == 1 and (
                (protocol in ("vless", "vless-wss") and payload.startswith("vless://"))
                or (protocol == "hysteria" and payload.startswith(("hysteria2://", "hy2://")))):
            try:
                auth, separator, _ = urlsplit(payload).netloc.rpartition("@")
            except ValueError:
                continue
            if not separator or not auth:
                continue
            auth = unquote(auth)
            if protocol in ("vless", "vless-wss"):
                auth = auth.lower()
            apps = _SUBSCRIPTION_APPS
        else:
            continue
        _, import_name = entry_name(plan_value, entry)
        payload = named_payload(plan_value, entry, payload, import_name)
        candidates.append((protocol, identifier, digest(auth.encode()), apps, payload))
    identifiers = Counter((protocol, identifier) for protocol, identifier, *_ in candidates)
    keys = Counter((protocol, key) for protocol, _, key, *_ in candidates)
    for protocol, identifier, key, apps, payload in candidates:
        if identifiers[protocol, identifier] == keys[protocol, key] == 1:
            yield protocol, identifier, apps, (payload.rstrip("\n") + "\n").encode()



def _refresh(page_settings, inventory, store, save):
    inventory = list(page_entries(page_settings, inventory or ()))
    previous = store.json(_SUBSCRIPTION_STATE, {})
    try:
        plan_value = plan(page_settings, inventory)
        subscriptions, files = {}, {}
        if plan_value.enabled:
            for protocol, identifier, apps, payload in _subscription_credentials(plan_value, inventory):
                for app in apps:
                    key = digest(f"{plan_value.route_id}:{app}:{protocol}:{identifier}".encode())
                    token = previous.get(key) or secrets.token_urlsafe(24)
                    subscriptions[protocol, identifier, app] = token
                    files[key] = (token, payload)
        artifact = render(plan_value, inventory, subscriptions) if plan_value.enabled else None
    except ClientPageError:
        _reconcile_subscriptions(store, previous, {})
        _withdraw(store, save)
        return {"withdrawn": True, "reason": "invalid"}
    _reconcile_subscriptions(store, previous, files)
    if not plan_value.enabled:
        _withdraw(store, save)
        return {"withdrawn": True, "reason": "disabled"}
    relative = "client-page/index.html"
    store.write(relative, artifact.html)
    receipt = {
        "enabled": True,
        "routeId": plan_value.route_id,
        "coverage": plan_value.coverage,
        "missing": list(plan_value.missing),
        "refreshSeconds": plan_value.refresh_seconds,
        "artifact": relative,
        "digest": artifact.digest,
        "headers": artifact.headers,
    }
    # The bearer path is needed by the caller to configure the route, but it
    # must not enter the persisted JSON receipt (OR-49/T-12).
    store.save("client-page/receipt.json", receipt)
    if save:
        save()
    return dict(receipt, path=plan_value.path)


def page_entries(settings, inventory):
    hidden = {user.casefold() for user in _field(settings, "hidden_users", ())}
    hidden_exact = set(_field(settings, "hidden_users_exact", ()))
    aliases = {name.casefold(): label for name, label in _field(settings, "names", {}).items()}
    key_label = _field(settings, "key_label")
    for entry in inventory:
        if not isinstance(entry, dict) or _is_forbidden(entry):
            yield entry
            continue
        credential = str(entry.get("credentialId") or "")
        protocol = entry.get("protocol")
        prefix = {"outline-wss": "outline-", "amneziawg": "amneziawg-",
                  "hysteria": "hysteria-"}.get(protocol, "")
        user = str(entry.get("clientName") or credential.removeprefix(prefix))
        if user in hidden_exact or user.casefold() in hidden:
            continue
        label = aliases.get(user.casefold()) or aliases.get(credential.casefold())
        shared = (protocol, credential) in {("mtproto", "mtproto"), ("hysteria", "hysteria")}
        yield {**entry, "clientName": None if shared else user or None,
               "displayName": label or entry.get("displayName"),
               "keyLabel": key_label, "shared": shared}


def _reconcile_subscriptions(store, previous, files):
    def filename(token):
        if not isinstance(token, str) or not re.fullmatch(SUBSCRIPTION_TOKEN, token):
            raise ClientPageError("Invalid saved subscription token")
        return "client-page" + SUBSCRIPTION_PREFIX + token + ".txt"

    current = {key: token for key, (token, _) in files.items()}
    if current != previous:
        for key in previous.keys() - current.keys():
            store.remove(filename(previous[key]))
        # Track new tokens before publishing their files so a retry can revoke them.
        store.save(_SUBSCRIPTION_STATE, current)
    for token, payload in files.values():
        path = filename(token)
        if store.read(path) != payload:
            store.write(path, payload)


def _withdraw(store, save=None) -> None:
    store.remove("client-page/index.html")
    store.save("client-page/receipt.json", {"enabled": False, "withdrawn": True})
    if save:
        save()
