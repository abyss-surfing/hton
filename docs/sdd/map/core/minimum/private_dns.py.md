# core/minimum/private_dns.py

HTON adapter for the optional Onomat private Unbound service. The minimum
installer delegates policy planning and native configuration rendering to
the packaged Onomat module.

- `resolve_pin(entry, allow_cached)` resolves the locked manifest. Offline
  installations may use the exact reviewed amd64 image configuration ID.
- `prepare(work, policy)` verifies the packaged public trust anchor digest
  and stages the rendered artifacts by digest. Authenticated forwarding
  snapshots the host CA bundle in the same artifact set.
- `probe(endpoint)` requires UDP and TCP answers for the built-in
  `localhost.` record at the private listener. It performs no upstream DNS
  query.

The minimum service lifecycle runs the pinned image's `unbound-checkconf` in
a networkless container before starting the resolver with the admitted
read-only bind mount. The installer uses the existing ownership receipts,
cutover, rollback and retirement paths.
