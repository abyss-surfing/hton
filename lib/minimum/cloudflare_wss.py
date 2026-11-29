"""Manage an opt-in VLESS WebSocket origin for a remotely managed Cloudflare Tunnel."""
import argparse
import fcntl
import json
import hmac
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "hton-cloudflare-wss"
PORT = 18080


def private_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"{path.name} must be an owner-only regular file")
    return path.read_text().strip()


def protect_permissions(directory):
    """Keep tunnel credentials private after the installer adopts .secrets."""
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("The cloudflare-wss directory must be an owned directory")
    os.chmod(directory, 0o700)
    for path in directory.iterdir():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("Cloudflare WSS state must contain only owned regular files")
        os.chmod(path, 0o600)


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data + "\n")
            output.close()
            os.chmod(temporary, 0o600)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def render(host, client_id, route, connector):
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host):
        raise ValueError("Set hostname to a lowercase public DNS name")
    if not re.fullmatch(r"(?:docker\.io/)?cloudflare/cloudflared@sha256:[a-f0-9]{64}", connector):
        raise ValueError("Set image to a pinned Cloudflare cloudflared digest")
    if str(UUID(client_id)) != client_id or not re.fullmatch(r"/[a-f0-9]{48}", route):
        raise ValueError("Invalid saved VLESS identity")
    config = {
        "log": {"loglevel": "warning"},
        "inbounds": [{
            "listen": "127.0.0.1", "port": PORT, "protocol": "vless",
            "settings": {"clients": [{"id": client_id}], "decryption": "none"},
            "streamSettings": {"network": "ws", "wsSettings": {"path": route}},
        }],
        "outbounds": [{"protocol": "freedom"}],
        "routing": {"domainStrategy": "IPOnDemand", "rules": [{
            "type": "field", "ip": ["geoip:private", "169.254.0.0/16", "100.64.0.0/10"],
            "outboundTag": "blocked",
        }]},
    }
    config["outbounds"].append({"protocol": "blackhole", "tag": "blocked"})
    locked = json.loads((ROOT / "platform/images.lock.json").read_text())
    xray_image = locked["images"]["xray"]["reference"]
    restricted = {
        "user": f"{os.getuid()}:{os.getgid()}", "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"], "restart": "unless-stopped",
    }
    compose = {"services": {
        "origin": {
            **restricted, "image": xray_image, "entrypoint": ["/usr/local/bin/xray"],
            "command": ["run", "-config", "/origin.json"],
            "environment": {"XRAY_LOCATION_ASSET": "/usr/local/share/xray"},
            "volumes": ["./origin.json:/origin.json:ro"],
        },
        "connector": {
            **restricted, "image": connector, "network_mode": "service:origin",
            "depends_on": ["origin"],
            "command": ["tunnel", "--no-autoupdate", "run", "--token-file", "/tunnel-token"],
            "volumes": ["./token:/tunnel-token:ro"],
        },
    }}
    query = urlencode({"encryption": "none", "security": "tls", "sni": host,
                       "type": "ws", "host": host, "path": route})
    uri = f"vless://{client_id}@{host}:443?{query}#HTON-Cloudflare-WSS"
    return config, compose, uri


def personal_profiles(entries, seed, template):
    """Use a separate UUID per native credential, rotated with its direct key."""
    profiles = []
    for entry in entries:
        uri = entry.get("payload")
        if entry.get("status") != "active" or not uri or entry.get("protocol") != "vless":
            continue
        try:
            direct = UUID(urlsplit(uri).username)
        except (ValueError, TypeError, AttributeError):
            continue
        message = direct.bytes + entry["credentialId"].encode()
        key = UUID(bytes=hmac.digest(seed, message, "sha256")[:16], version=4)
        profiles.append({**entry, "protocol": "vless-wss",
                         "payload": "vless://" + str(key) + "@" + template.split("@", 1)[1]})
    return profiles


def page_profiles(entries, root):
    """Only reconcile a running tunnel. Never start a disabled route on page refresh."""
    directory = root / ".secrets/cloudflare-wss"
    if not (directory / "compose.json").exists():
        return []
    if not entries and not (directory / "page-seed").exists():
        return []
    lock = None
    try:
        if directory.parent.is_symlink() or directory.is_symlink():
            return []
        lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(lock)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            return []
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        compose = ["docker", "compose", "--project-name", PROJECT,
                   "--file", str(directory / "compose.json")]

        def run(*args):
            return subprocess.run([*compose, *args], check=True, capture_output=True,
                                  text=True, timeout=45).stdout

        saved = json.loads(private_file(directory / "identity.json"))
        config, definition, template = render(private_file(directory / "hostname"),
            saved["id"], saved["path"], private_file(directory / "image"))
        if definition != json.loads(private_file(directory / "compose.json")):
            raise ValueError("Unexpected tunnel definition")
        if set(run("ps", "--status", "running", "--services").split()) != {"origin", "connector"}:
            return []
        seed = directory / "page-seed"
        if not seed.exists():
            save(seed, secrets.token_hex(32))
        secret = bytes.fromhex(private_file(seed))
        if len(secret) != 32:
            raise ValueError("Invalid page seed")
        profiles = personal_profiles(entries, secret, template)
        clients = config["inbounds"][0]["settings"]["clients"]
        clients.extend({"id": key} for key in sorted(urlsplit(p["payload"]).username for p in profiles))
        origin = directory / "origin.json"
        applied = directory / "page-applied.json"
        roster = [item["id"] for item in clients]
        if (json.loads(private_file(origin)) != config or not applied.exists()
                or json.loads(private_file(applied)) != roster):
            # A replaced bind-mounted file requires new containers. Record success last.
            applied.unlink(missing_ok=True)
            save(origin, json.dumps(config, indent=2))
            run("run", "--rm", "--no-deps", "origin", "run", "-test", "-config", "/origin.json")
            run("up", "-d", "--force-recreate", "--wait")
            save(applied, json.dumps(roster))
        return profiles
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        print("Cloudflare WSS profile refresh unavailable. Check the tunnel configuration.", file=sys.stderr)
        return []
    finally:
        if lock is not None:
            os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "up", "status", "down"))
    args = parser.parse_args()
    directory = ROOT / ".secrets/cloudflare-wss"
    for parent in (directory.parent, directory):
        if parent.is_symlink():
            raise ValueError("The private tunnel directory must not be a symlink")
    info = directory.stat()
    if info.st_uid != os.getuid():
        raise ValueError("The cloudflare-wss directory must have mode 0700 and belong to the caller")
    protect_permissions(directory)
    lock = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    fcntl.flock(lock, fcntl.LOCK_EX)
    compose = ["docker", "compose", "--project-name", PROJECT,
               "--file", str(directory / "compose.json")]
    if args.action == "status":
        subprocess.run([*compose, "ps"], check=True)
        return
    if args.action == "down":
        subprocess.run([*compose, "down"], check=True)
        return

    hostname = private_file(directory / "hostname")
    image = private_file(directory / "image")
    if args.action == "up":
        if not re.fullmatch(r"[A-Za-z0-9_+/=-]+", private_file(directory / "token")):
            raise ValueError("Set token to the connector token for the named Cloudflare Tunnel")
    identity = directory / "identity.json"
    if identity.exists() or identity.is_symlink():
        saved = json.loads(private_file(identity))
    else:
        saved = {"id": str(uuid4()), "path": "/" + secrets.token_hex(24)}
        # Exclusive creation keeps the credentials stable across concurrent first runs.
        fd = os.open(identity, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump(saved, output)
    config, definition, uri = render(hostname, saved["id"], saved["path"], image)
    save(directory / "origin.json", json.dumps(config, indent=2))
    save(directory / "compose.json", json.dumps(definition, indent=2))
    save(directory / "profile.uri", uri)
    if args.action == "up":
        subprocess.run([*compose, "run", "--rm", "--no-deps", "origin",
                        "run", "-test", "-config", "/origin.json"], check=True)
        subprocess.run([*compose, "up", "-d", "--force-recreate", "--wait"], check=True)
        print("Started the tunnel containers. Confirm connector health and test the private profile.")
    else:
        print("Prepared profile.uri and runtime files in the private tunnel directory.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        if isinstance(error, FileNotFoundError):
            print("Cloudflare WSS: a required private input or runtime tool is missing.", file=sys.stderr)
        else:
            print(f"Cloudflare WSS: {error}", file=sys.stderr)
        sys.exit(1)
