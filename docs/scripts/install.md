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

1. **Installation settings** defaults to **All**, which enables the four optional
   protocols. **Custom** asks about each protocol, with the saved selection as
   the starting point. Explicit `--with` or `--without` supplies the protocol
   choice directly to the HTON installer.
2. **Users** defaults to **Basic**, which keeps the existing clients or the
   initial client on a new managed install. **All** adds missing names from the
   top-level `users` list in the private `.secrets/profile.yml`.
3. **Website** defaults to **Default**, which stages the default branch of the
   public static GitHub repository in `site.githubRepository`. Use `owner/repo`
   or `https://github.com/owner/repo`. The archive needs an `index.html` or
   `index.htm` at its root. Without a repository setting, the installer checks
   the configured or local site. **None** serves the HTTPS 403 page.

For a Tartarus deploy use the server checkout’s private HTON profile. The
existing `scripts/deploy --with-secrets` option delivers local secrets to the
server. `--yes` skips these menus and uses the existing unattended selection.
