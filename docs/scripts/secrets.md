# hton secrets

Manage the standalone full-profile secrets repository.

## Usage

```sh
./scripts/hton/secrets init [--yes] [--json]
./scripts/hton/secrets import [--json]
./scripts/hton/secrets status [--json]
./scripts/hton/secrets set KEY [VALUE] [--json]
./scripts/hton/secrets --root DIR COMMAND ...
```

`set` prompts without echo when VALUE is omitted; `status` never prints secret values.

Import preserves the installed client-access URL across profile deliveries.
An explicit empty `root.core.clientAccessPage.path` disables the page. Use
`scripts/install --rotate-client-page` to replace an active URL.

## Platform

Linux and macOS only. The entry point is a Bash launcher and is not available on Windows.

## Project script

[`scripts/secrets`](../../scripts/secrets)
