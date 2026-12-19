# The official ODCS JSON Schema, vendored

`odcs-json-schema-v3.0.2.json` is the JSON Schema of the Open Data Contract Standard (ODCS) v3.0.2, published by Bitol (LF AI & Data),
byte for byte as released. `tests/unit/test_odcs_contracts.py` validates every `contracts/odcs/*.odcs.yaml` against the schema of the
`apiVersion` it declares, and checks this file against the hash below.

- Source: https://github.com/bitol-io/open-data-contract-standard/blob/v3.0.2/schema/odcs-json-schema-v3.0.2.json
- Release tag: `v3.0.2`, commit `009d4e88d781f148c490b02129c9da333aa2b440`
- Licence: Apache-2.0 (named in `NOTICE`)
- SHA-256 of the file with LF line endings:

sha256: fc9d774ea73d13b473a52868eb8e66784f3a031794d1d22dd94d76f8c9c07c79

A contract moves to a newer `apiVersion` only with that version's schema vendored beside this one by the same steps: downloaded from its
release tag unchanged, its source, tag, commit and SHA-256 recorded here, and its entry added to `NOTICE`.
