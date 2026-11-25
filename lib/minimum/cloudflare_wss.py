"""Manage an opt-in VLESS WebSocket origin for a remotely managed Cloudflare Tunnel."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlencode
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
PROJECT = "hton-cloudflare-wss"
PORT = 18080


def private_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"{path.name} must be an owner-only regular file")
    return path.read_text().strip()


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data + "\n")
            output.close()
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "up", "status", "down"))
    args = parser.parse_args()
    directory = ROOT / ".secrets/cloudflare-wss"
    for parent in (directory.parent, directory):
        if parent.is_symlink():
            raise ValueError("The private tunnel directory must not be a symlink")
    info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("The cloudflare-wss directory must have mode 0700 and belong to the caller")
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
