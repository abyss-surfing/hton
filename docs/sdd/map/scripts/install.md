# scripts/install

Stable ID: `cmd.install` · Selected package: `M1-E` · Status: planned M1 contract

Thin rollout entry, no duplicated domain policy. Canonical authorities: `docs/plans/INSTALLATION-IMPLEMENTATION.md`,
`docs/sdd/INSTALLATION-FILE-GRAPH.md`, owning area SDD and `docs/INTERFACES.md`.
This contract does not assert implemented methods or authorize execution.

## Methods and typed results

- `run(common flags, source, saved settings and optional minimum install directory) -> exit code`.

## Calls

- `run` -> `shell.project.hton_cli`.

## Called by

Entry/declarative/final-evidence artifact; producer/consumer binding is in the plan.

## State, effects and errors

Use the owning SDD's exact receipt/read-set and explicit effect scope. Pure planning/
rendering/encoding does not invoke filesystem mutations, Docker or network. Effect
methods require journal intent, exact owned resources and approved operation context;
errors are typed and redact keys, URL paths, native output and source snippets.
One writer per owned path. Product tests run only after all M1 packages integrate.

## Historical baseline contract (superseded where M1 differs)

# scripts/install

Stable ID: cmd.install · M0 · source

OR-17/D111 orchestrator. run accepts declared install options/common flags, resolves
configured target and compares physical CWD. Outside target, preflight source,
obtain sudo, invoke scripts/deploy for groups/modes/current-source replacement, cd into
target and invoke target scripts/setup. Inside target skip delivery and invoke setup.
Setup owns all parameter/secret collection and Core entry. Install never duplicates
configuration or Docker logic. Dry-run from source previews delivery read-only.

Shared shell seam: hton_install_target(source, target, literal options). Preserve
quoted arguments and all common flags; propagate deploy failure without setup.
Target/setup missing is actionable failure. No release archive or Rust build runs
here. Canonical input: docs/CLI.md, OWNER-REQUIREMENTS OR-14/16/17,
INTERFACES.md, specs/sdd-minimum-installation.md. New command supersedes older
derived direct-Core/source-location comparison wording.

The active minimum installer collects the OR-79 protocol, private user roster
and website choices. `lib/minimum/install.py` coordinates the choices and native
reconciliation. In an empty document root, `D` uses the saved website
repository or asks for one, `G` generates a welcome page, and `N` serves the
403 page. `lib/secrets_store.py` reads the private roster and repository.
`lib/minimum/website.py` validates repository identifiers before retrieval and
stages and validates bounded ZIP archives. `lib/minimum/website_reader.py`
invokes the bundled Hetaira entry point with the validated remote and
a single repository's read-only credentials mount. The minimum artifact
includes its local Docker build context under `lib/minimum/website-reader/`.
If the reader build fails and Buildx is absent from the installer's isolated
Docker CLI configuration, it reports the missing system-wide plugin.
On SSH denial, `website_reader.setup_ssh_key(directory, remote, ask)` uses
the optional [registration interface](../../../INTERFACES.md#optional-hetaira-website-registration)
and returns only when a HEAD retry is allowed. Only interactive installations
can create keys or authorize a manual retry.
