"""Explicit setup publication observation and provider-neutral manual assistance."""
from __future__ import annotations
import ipaddress
import json
import re
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from docker import run, valid_domain
from storage import InstallError

RESOLVERS = {'cloudflare': 'https://cloudflare-dns.com/dns-query', 'google': 'https://dns.google/resolve'}


def get(url, *, accept='text/plain'):
    return run(['/usr/bin/curl','--disable','--silent','--show-error','--noproxy','*',
        '--proto','=https','--connect-timeout','5','--max-time','10','--fail',
        '--header','Accept: '+accept,url],timeout=12,limit=65536)


def public_ipv4(value):
    try:
        address=ipaddress.ip_address(value)
    except ValueError as error:
        raise InstallError('Publication address must be a public IPv4 address') from error
    if address.version != 4 or not address.is_global:
        raise InstallError('Publication address must be a public IPv4 address')
    return str(address)


def external_ipv4():
    data=get('https://1.1.1.1/cdn-cgi/trace').decode('ascii')
    values=[line[3:] for line in data.splitlines() if line.startswith('ip=')]
    if len(values)!=1:
        raise InstallError('External IPv4 observation failed; configure core.edge.publication.addresses explicitly')
    return public_ipv4(values[0])


def records(domain, kind, resolver):
    if resolver not in RESOLVERS:
        raise InstallError('Publication resolver must be cloudflare or google')
    data=json.loads(get(RESOLVERS[resolver]+'?'+urlencode({'name':domain,'type':kind}),accept='application/dns-json'))
    if data.get('Status') not in (0,3) or data.get('TC'):
        raise InstallError('Public DNS lookup was unsuccessful; no publication was assumed')
    if data.get('Status')==3:
        return []
    numeric=1 if kind=='A' else 28
    aliases={domain.rstrip('.').lower()}
    answers=data.get('Answer') or []
    if not isinstance(answers,list) or len(answers)>128:
        raise InstallError('Public DNS answer exceeds its supported bound')
    for _ in range(8):
        for item in answers:
            if item.get('type')==5 and item.get('name','').rstrip('.').lower() in aliases:
                aliases.add(item['data'].rstrip('.').lower())
    values=set()
    for item in answers:
        if item.get('type')==numeric and item.get('name','').rstrip('.').lower() in aliases:
            address=ipaddress.ip_address(item['data'])
            if address.version!=(4 if kind=='A' else 6):
                raise InstallError('Public DNS address family differs from the query')
            values.add(str(address))
    return sorted(values)


def instructions(domain, expected, actual, ipv6):
    return ('DNS does not match the configured public entry point.\n'
        +'Domain: '+domain+'\nExpected A: '+', '.join(expected)+'\nObserved A: '+(', '.join(actual) or '(missing)')
        +'\nObserved AAAA: '+(', '.join(ipv6) or '(none)')
        +'\nIn your DNS provider panel, set the A record for this domain to the expected IPv4 address(es).'
        +'\nRemove other A records and remove AAAA records for this IPv4-only installation.'
        +'\nFor the zone root, the record name is usually @; for a subdomain, use its relative name.'
        +'\nDisable DNS proxy/CDN mode for this direct entry point, save, and wait for DNS caches to update.'
        +'\nIf using NAT or a load balancer, configure its public entry addresses instead of the outbound IP.'
        +'\nPress Enter to check again, or type cancel to stop')


def check(domain, edge, *, interactive, prompt):
    settings=edge.get('publication',{})
    if not isinstance(settings,dict):
        raise InstallError('Invalid core.edge.publication configuration')
    mode=settings.get('mode','direct')
    expected=settings.get('addresses')
    if mode!='direct':
        raise InstallError('This minimum HTTP profile requires a direct entry point; shared frontend challenge routing needs an explicit supported policy')
    if expected is None:
        expected=[external_ipv4()]
    if not isinstance(expected,list) or not 1<=len(expected)<=8:
        raise InstallError('Configure one to eight public entry IPv4 addresses')
    expected=sorted({public_ipv4(address) for address in expected})
    resolver=settings.get('resolver','cloudflare')
    for attempt in range(5):
        actual=records(domain,'A',resolver);ipv6=records(domain,'AAAA',resolver)
        if actual==expected and not ipv6:
            return {'status':'matched','resolver':resolver,'domain':domain,'addresses':expected}
        text=instructions(domain,expected,actual,ipv6)
        if not interactive:
            raise InstallError(text.rsplit('\nPress Enter',1)[0]+'\nCorrect DNS and repeat scripts/setup')
        if prompt(text).lower() not in ('','retry'):
            raise InstallError('DNS setup cancelled; Amnezia was not changed')
    raise InstallError('DNS still differs after five checks; correct the records and repeat scripts/setup')


class NoCloudflareRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def cloudflare_request(token, path, payload=None):
    request = Request(
        'https://api.cloudflare.com/client/v4' + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
    )
    try:
        with build_opener(ProxyHandler({}), NoCloudflareRedirects()).open(request, timeout=15) as response:
            body = response.read(65537)
            if len(body) > 65536:
                raise ValueError("Cloudflare response exceeds its bound")
            result = json.loads(body)
    except (OSError, URLError, ValueError):
        raise InstallError('Cloudflare DNS API request failed; check connectivity and token permissions') from None
    if not isinstance(result, dict) or result.get('success') is not True:
        raise InstallError('Cloudflare rejected the DNS request; check zone and DNS Edit permissions')
    return result.get('result')


def ensure_mtproto_dns(domain, hostname, edge, token):
    """Create an exact DNS-only entry in an existing Cloudflare zone."""
    if not valid_domain(domain) or not valid_domain(hostname) or domain == hostname:
        raise InstallError('Cloudflare MTProto publication requires a dedicated DNS hostname')
    if not re.fullmatch(r'[A-Za-z0-9_-]{20,256}', token):
        raise InstallError('Invalid Cloudflare API token format')
    settings = edge.get('publication', {})
    if not isinstance(settings, dict) or settings.get('mode', 'direct') != 'direct':
        raise InstallError('Automatic MTProto DNS requires a direct publication entry point')
    addresses = settings.get('addresses')
    if addresses is not None and (not isinstance(addresses, list) or len(addresses) != 1):
        raise InstallError('Automatic MTProto DNS requires exactly one public entry IPv4 address')
    address = public_ipv4(addresses[0]) if addresses is not None else external_ipv4()
    resolver = settings.get('resolver', 'cloudflare')
    if records(domain, 'A', resolver) != [address] or records(domain, 'AAAA', resolver):
        raise InstallError('Primary HTTPS DNS must resolve to the public entry IPv4 before MTProto publication')

    labels = hostname.split('.')
    for index in range(1, len(labels) - 1):
        zone = '.'.join(labels[index:])
        zones = cloudflare_request(token, '/zones?' + urlencode({'name': zone, 'status': 'active'}))
        if not isinstance(zones, list):
            raise InstallError('Unexpected Cloudflare zone response')
        if zones:
            if len(zones) != 1 or not re.fullmatch(r'[0-9a-f]{32}', zones[0].get('id', '')):
                raise InstallError('Cloudflare DNS zone could not be uniquely identified')
            break
    else:
        raise InstallError('No active Cloudflare zone found for the MTProto hostname')

    path = '/zones/' + zones[0]['id'] + '/dns_records'
    existing = cloudflare_request(token, path + '?' + urlencode({'name': hostname}))
    if not isinstance(existing, list):
        raise InstallError('Unexpected Cloudflare DNS record response')
    desired = {'type': 'A', 'name': hostname, 'content': address, 'proxied': False}
    routing = [record for record in existing if record.get('type') in ('A', 'AAAA', 'CNAME', 'NS')]
    if routing:
        if len(routing) != 1 or any(routing[0].get(key) != value for key, value in desired.items()):
            raise InstallError('Cloudflare DNS conflict for ' + hostname + '; choose a dedicated MTProto hostname')
    else:
        cloudflare_request(token, path, {**desired, 'ttl': 60})

    for attempt in range(61):
        if records(hostname, 'A', resolver) == [address] and not records(hostname, 'AAAA', resolver):
            return
        if attempt < 60:
            time.sleep(5)
    raise InstallError('Cloudflare MTProto DNS has not propagated yet; repeat the installation after DNS propagation')
