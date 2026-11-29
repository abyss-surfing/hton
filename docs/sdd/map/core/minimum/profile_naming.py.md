# lib/minimum/profile_naming.py

Stable ID `core.minimum.profile-naming`. Owns client-page export names under OR-85/D186.

- `valid_template(template)` validates named fields and rejects path separators
  and control characters.
- `template_variables(domain, aliases, server, protocol, client, credential)`
  resolves the domain alias and produces the template inputs.
- `profile_name(template, variables)` renders a bounded filename stem.
- `legacy_filename_stem(label, client, protocol)` supports existing keyLabel settings.

Configuration validates the private options and the client page uses the
resulting name for downloads and VLESS import labels. The module performs no
I/O.
