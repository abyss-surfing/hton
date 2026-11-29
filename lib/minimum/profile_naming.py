"""Shared naming rules for client-page downloads and import profiles."""

import re
from string import Formatter

DEFAULT_TEMPLATE = "{domain_alias}-{server}-{protocol}"
_FIELDS = {"domain_alias", "domain", "server", "protocol", "client", "credential"}
_ALIAS = re.compile(r"[\w-]{1,63}")
_SCHEMES = {"outline-wss": "outline", "hysteria": "hysteria2"}


def valid_alias(value):
    return isinstance(value, str) and bool(_ALIAS.fullmatch(value))


def valid_template(template):
    if not isinstance(template, str) or not 1 <= len(template) <= 160:
        return False
    try:
        parts = list(Formatter().parse(template))
    except ValueError:
        return False
    return all(
        (field is None or field in _FIELDS and not spec and conversion is None)
        and not re.search(r'[/\\\x00-\x1f\x7f]', literal)
        for literal, field, spec, conversion in parts
    ) and any(field is not None or _filename_segment(literal) for literal, field, _, _ in parts)


def template_variables(domain, aliases, server, protocol, client, credential):
    domain = (domain or "").rstrip(".").lower()
    alias = next((aliases[suffix] for index in range(domain.count(".") + 1)
                  if (suffix := domain.split(".", index)[-1]) in aliases), None)
    return {
        "domain_alias": alias or domain or "server",
        "domain": domain or "server",
        "server": server or "hton",
        "protocol": _SCHEMES.get(protocol, protocol) or "vpn",
        "client": client or "client",
        "credential": credential or "client",
    }


def _filename_segment(value):
    return re.sub(r"[^\w.-]+", "-", str(value or "")).strip(".-_")


def profile_name(template, variables):
    value = _filename_segment(template.format_map(variables))
    if not value:
        value = _filename_segment(DEFAULT_TEMPLATE.format_map(variables))
    value = value.encode("utf-8")[:200].decode("utf-8", "ignore").rstrip(".-")
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]", value.split(".", 1)[0], re.I):
        return "_" + value
    return value


def legacy_filename_stem(label, client, protocol):
    return "-".join(
        _filename_segment(value)[:64] or fallback
        for value, fallback in ((label, "server"), (client, "client"), (protocol, "vpn"))
    )
