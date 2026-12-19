# The official ODCS JSON Schema, vendored

`odcs-json-schema.json` is the JSON Schema of the Open Data Contract Standard (ODCS), published by Bitol (LF AI & Data), byte for byte as
released; upstream it is `schema/odcs-json-schema-v3.0.2.json`. Its version is recorded here, not in its name (decision 0026).
`tests/unit/test_odcs_contracts.py` validates every `contracts/odcs/*.odcs.yaml` against it, requires each contract to declare the
`apiVersion` below, and checks the file against the hash below.

- Source: https://github.com/bitol-io/open-data-contract-standard/blob/v3.0.2/schema/odcs-json-schema-v3.0.2.json
- Release tag: `v3.0.2`, commit `009d4e88d781f148c490b02129c9da333aa2b440`
- Licence: Apache-2.0 (named in `NOTICE`)
- The ODCS version it validates, and the SHA-256 of the file with LF line endings:

apiVersion: v3.0.2
sha256: fc9d774ea73d13b473a52868eb8e66784f3a031794d1d22dd94d76f8c9c07c79

A contract moves to a newer `apiVersion` only with that version's schema vendored here by the same steps: downloaded from its release tag
unchanged, its source, tag, commit, `apiVersion` and SHA-256 recorded here, and its entry in `NOTICE` updated.
