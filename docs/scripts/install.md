# hton install

Install or reconcile the stack: deploy the current source when it differs, then run the installed setup as root.

## Usage

```sh
./scripts/hton/install [OPTIONS]
./scripts/hton/install --help
```

Run from the cloned project root. Common options include `--profile`, `--site-domain`, `--certificate-email` and `--with`/`--without`; `--help` lists the exact set. On Ubuntu/Debian, missing Python 3 is bootstrapped with root/sudo and ordinary package-install consent before target resolution. Minimum setup then bootstraps its remaining Python and Docker dependencies. A preview without Python stops with guidance and installs nothing. Existing foreign containers are remapped only with explicit local consent.

The managed installer prints each major stage as it starts, including certificate preparation, connectivity checks, and timer setup.

## Platform

Linux and macOS only. The entry point is a Bash launcher and is not available on Windows.

## Project script

[`scripts/install`](../../scripts/install)

### Interactive choices

1. **Which optional protocols should HTON enable?** defaults to **A (Enable all)**, which enables the four optional
   protocols. **C (Choose protocols one by one)** asks about each protocol, with the saved selection as
   the starting point. Explicit `--with` or `--without` supplies the protocol
   choice directly to the HTON installer.
2. **Should HTON add VPN users from the server’s private profile?** defaults to **B**, which keeps the existing clients or the
   initial client on a new managed install. **A** adds missing names from the
   top-level `users` list in the private `.secrets/profile.yml`.
3. HTON checks `/var/www/html`. If it contains `.git`, `P` (default) pulls
   with fast-forward only, and `S` serves the current checkout. If the pull fails, choose `S` (default) to continue with the current checkout or `Q` to stop. A local
   `index.html` or `index.htm` without `.git` is served automatically. Without
   either, `R` stages a public GitHub repository, `G` generates an Apache-style
   welcome page, and `S` (default) serves the HTTPS 403 page.

MTProto chooses a random single-word subdomain of the configured HTON domain
and includes it in the HTTPS certificate. When prompted, press Enter to use
the suggestion or enter your own subdomain. HTON remembers the choice for
this server and service, including after a failed certificate issuance.
DNS-01 can issue it through the
configured provider. HTTP-01 requires the subdomain to resolve to this server,
for example through wildcard DNS. Use `--mtproto-camouflage` on the HTON
installer to select an unused subdomain explicitly. To use a sibling of the
site hostname, set `modules.mtproto.settings.camouflageZone` in the private
profile to the parent DNS zone. Without that setting HTON uses the configured
certificate wildcard domain. If neither is configured, a site like
`us.example.com` uses `example.com`. Other DNS zone layouts can set
`camouflageZone` explicitly.
If an HTTP server already owns TCP/80, the installer verifies the challenge
route on every requested certificate hostname. Configure
`core.certificates.http.webroot` if automatic discovery cannot find that webroot.

For a Tartarus deploy use the server checkout’s private HTON profile. The
existing `scripts/deploy --with-secrets` option delivers local secrets to the
server. `--yes` skips these menus and uses the existing unattended selection.
