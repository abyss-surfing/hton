# hton install

Install or reconcile the stack: deploy the current source when it differs, then run the installed setup as root.

For Echo, combine `--echo-managed` with `--test-sni NAME --test-tunnel-port PORT`. HTON reserves one inactive loopback route. Only the owning Echo run can release its active mapping. A restart clears the mapping. After stopping Echo, use `--no-test-tunnel` to remove the reservation. Without `--echo-managed`, the test flags configure a static route.

## Usage

```sh
./scripts/hton/install [OPTIONS]
./scripts/hton/install --help
```

Run from the cloned project root. Common options include `--profile`, `--site-domain`, `--certificate-email` and `--with`/`--without`; `--help` lists the exact set. On Ubuntu/Debian, missing Python 3 is bootstrapped with root/sudo and ordinary package-install consent before target resolution. Minimum setup then bootstraps its remaining Python and Docker dependencies. A preview without Python stops with guidance and installs nothing. Existing foreign containers are remapped only with explicit local consent.

For a minimum installation, `--install-dir /opt/hton-instance` selects an explicit
direct child of `/opt`. Delivery saves that choice in the installed bootstrap
configuration and leaves the source bootstrap file intact.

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
   either, `D` stages the Git repository saved as
   `site.githubRepository` in the private profile. When the profile has no
   repository, choosing `D` prompts for one. `R` lets you enter a new repository. `G` generates an Apache-style
   welcome page, and `N` serves the HTTPS 403 page. The menu defaults to `D`
   when a repository is saved and to `N` otherwise. A `--yes` install with
   an empty document root uses the saved repository when present.

Use `https://git.example.com/group/site.git`,
`ssh://git@git.example.com:2222/group/site.git`, or
`git@git.example.com:group/site.git`. GitHub also accepts `owner/repo`
as shorthand for `https://github.com/owner/repo`. The default branch must
have an `index.html` or `index.htm` at its root. HTON builds the bundled
Hetaira reader image locally on first use. The build needs Docker and
access to the Debian package mirrors and base image registry.

For private HTTPS repositories, HTON asks for the repository username
and a read token without echoing them. For SSH, confirm the host
fingerprints against a trusted source, then register the displayed public
key with read-only repository access when prompted. HTON reuses the saved
credentials on retry and on unattended installs. A host key mismatch
requires checking the saved key before retrying.

For SSH as `git` on GitHub port 22, HTON first tries an optional private
Hetaira socket at `/run/hetaira/website.sock`. It sends the repository name,
the public key without comments and a read-only request. Success triggers
one HEAD retry. Without authorization, interactive setup shows the public
key and repository settings link. Unattended setup requires a saved key
and fails if the repository remains inaccessible.

The selected repository's credential files are mode `0600` under
`.secrets/website/<hash>/`. The directory name is the SHA-256 of the exact
Git remote passed to the reader, with GitHub shorthand expanded. For
multiple servers, put the shared repository setting under
`common/profile.yml` in the private profile tree. If delivering credentials
with `--with-secrets`, put each server's files under its own
`servers/<address>/files/website/<hash>/`. The reader mounts only the
selected directory and uses the current site and repository setting until
a new website snapshot stages successfully.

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
