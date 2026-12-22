# Vendored security standards

Third-party standards held here so that work without web access reads the published text,
never a requirement recalled from memory.

## `asvs-5.0.0.csv`

The OWASP Application Security Verification Standard (ASVS) 5.0.0, English, in the CSV form
OWASP publishes with the release.

| | |
|---|---|
| Source | <https://github.com/OWASP/ASVS/releases/download/v5.0.0_release/OWASP_Application_Security_Verification_Standard_5.0.0_en.csv> |
| Release tag | `v5.0.0_release` of <https://github.com/OWASP/ASVS>, commit `5cf9b032440be53ce345ab3c130fda46ba1ce7a2` |
| SHA-256 | `6124dba176dc563f66363a11ae0c47f9b86b8a4a84c66a793670bd196ed86cd5` (105,446 bytes, CRLF line ends) |
| Columns | `chapter_id`, `chapter_name`, `section_id`, `section_name`, `req_id`, `req_description`, `L` |
| Rows | 345 requirements: 70 at level 1, 183 at level 2, 92 at level 3 |

`L` is the level at which a requirement enters; a level includes every requirement of the
levels below it, so level 2 is the 253 rows whose `L` is 1 or 2.

**Licence.** OWASP Application Security Verification Standard 5.0.0, by the OWASP Foundation
and the ASVS project leaders and contributors, licensed under the Creative Commons
Attribution-ShareAlike 4.0 International licence (CC BY-SA 4.0,
<https://creativecommons.org/licenses/by-sa/4.0/>). The file is reproduced unmodified. A file
derived from it that reproduces its requirement text is an adaptation, shared under the same
licence with this attribution.

**Never edited by hand.** The file is the release asset byte for byte; `.gitattributes` marks
this folder `-text`, so no checkout converts its line ends, and
`sha256sum docs/security/vendor/asvs-5.0.0.csv` must print the hash above. A newer ASVS release
replaces it in a pull request that downloads the new asset and updates this table.
