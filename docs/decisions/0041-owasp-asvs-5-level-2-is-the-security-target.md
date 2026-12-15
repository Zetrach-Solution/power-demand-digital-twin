# 0041. OWASP ASVS 5.0 level 2 is the security target for the platform

- Date: 2026-11-06
- Decided by: project lead (D8 in `PGDT_state/lead/rulings/combined_proposal_1136_decisions_2026-11-06.md`, on the proposal in `PGDT_state/platform/security_roles_proposal_2026-11-06.md`)
- Status: accepted

## Context

The project lead asked for separate administrator and user accounts and for security to the current enterprise standard ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281)). The platform has a gateway (Caddy and Keycloak), an API, a front end and a publication database, and it is moving toward members who pay for the data and, later, a public showcase on outside hosting. Until now no yardstick said what "secure enough" means, so a gap could not be sized and a finding could not be called closed.

## Decision

1. **The target is OWASP Application Security Verification Standard 5.0 (released May 2025), level 2**, for the platform's own components: the gateway and identity (`conf/gateway/`), the API (`dt/api/`), the front end (`web/`) and the publication database (`pgdt_pub`, `db/pub/`). Level 2 is the usual level for an application that holds business-sensitive data. The version is pinned at 5.0.0; moving to a later version is a new record.
2. **A self-assessment against the level 2 requirements is made after the December demo**: each requirement recorded as met, not met or not applicable, with the file or setting that shows it. Findings become tickets. The assessment is a document in `docs/`, not a new checker.
3. **Before the demo, the security set of the proposal's section 3 is done** (access log with the caller and the bytes sent, one named administrator and a rotated bootstrap credential, administrator multi-factor authentication, a content security policy, a patch-cadence paragraph in `RUNBOOK.md`, a backup of Keycloak's data, and a test of how fast a disabled member loses access). The mechanism freeze stands: no new checker, contract or scheduled scan before the demo unless it removes or merges a mechanism.
4. **Leak prevention ranks with availability** in the security work, from outside attack and through member exports alike, because members pay for the data (ruling of 2026-11-06, point 4). Export fingerprinting is lossless only (D4).
5. **A red-team exercise** by an independent agent session runs after the baseline of point 3 is in place, on a loopback copy under written rules of engagement that the project lead signs (D9). It does not replace an external third-party assessment, which is expected before outside members sign in.
6. **Outside hosting needs its own baseline.** A system on AWS is a different system; this record's target applies to it, and its assessment, its red-team pass and the external assessment are done for it, not inherited from this host.

## Mainstream equivalent

ASVS is the mainstream yardstick for web application security: a numbered list of verifiable requirements in three levels, used by assessors and referred to by the OWASP Top 10 and the API Security Top 10. Level 1 is the floor for any application and is too low for data that members pay for; level 3 is meant for applications where failure endangers life or large sums and would cost more than the product justifies. Alternatives such as NIST SP 800-53 or ISO 27001 are organisation-wide management frameworks, not application checklists; the university's own rules (to be confirmed by the project lead with IIS) apply on top of this record, not instead of it.

## Consequences

- Every security finding is named by an ASVS requirement where one applies, so it can be closed by showing that requirement is met.
- The target is a commitment to assess, not a claim: nothing published may say the platform "complies with ASVS level 2" until the self-assessment of point 2 has been made and its not-met rows are closed or accepted by the project lead.
- A security change made before the demo is limited to point 3's list.
- Choosing the identity service on AWS (Keycloak or Amazon Cognito) is decided after the demo (D6) and must meet the same level.

## Evidence

[#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) (the combined proposal); [Zetrach-Solution/power-grid-dt-history#1138](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1138) and [Zetrach-Solution/power-grid-dt-history#1140](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1140) (the access log and the caller in it); `PGDT_state/platform/security_roles_proposal_2026-11-06.md`; OWASP ASVS 5.0.0 (owasp.org; its release and 17-chapter structure were read on 2026-11-06 in the proposal's section 2).
