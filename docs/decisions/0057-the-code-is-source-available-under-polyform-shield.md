# 0057. The code is source-available under PolyForm Shield 1.0.0

- Date: 2026-12-02
- Decided by: the project lead, in the Lead session (to-do row B5); recorded by the Lead
- Status: accepted when this pull request merges
- Amends: decision 0056, point 1 (the licence). Its other points stand: one repository, the data stay private, and the public repository
  starts from a fresh root behind the project lead's GO by hash.

## Context

Decision 0056 chose Apache-2.0 on the morning of 2026-12-02. Apache-2.0 lets anyone build and sell a competing product from the code.
The project may become a commercial product later, though that is not decided. The project lead wants others to be able to use the code,
but not to go around the project: anyone who wants to build a competing product should first contact the authors. Nothing had been
published under Apache-2.0, because the repository is still private, so the licence could still change without withdrawing anything.

The project lead's words in the Lead session on 2026-12-02, paraphrased in English:

- Use PolyForm Shield. Once an agreement is reached, the other party may do as agreed.
- The licensor is the project lead in person, by name; the code's home stays the organisation Zetrach-Solution on GitHub.
- The contact for other licences is a university address of the project lead's choosing, named in `NOTICE`.
- If the public repository goes ten years without maintenance, the code becomes Apache-2.0.

The ruling is kept in the Lead's state as `rulings/licence_polyform_shield_2026-12-02.md`.

## Decision

1. The code is licensed under the PolyForm Shield License 1.0.0, copied byte for byte from the PolyForm project's published text
   (`polyformproject/polyform-licenses`, branch `1.0.0` at commit `a2316cfa35d3`). The licensor is the project lead in person, named
   in `LICENSE` and `NOTICE`; a GitHub organisation is not a legal person that can grant or sign a licence. `LICENSE` opens with the
   required notice and a `Licensor Line of Business:` line.
   - What protects the code now is the Noncompete clause: no product may compete with the software itself, or with a product the
     licensor provides using it. No product is offered yet, so today only the first half applies.
   - The line covers a later case. The "Discontinued Products" clause lets anyone compete with a product the licensor has stopped
     providing, unless such a line names that line of business. It does not reserve a line of business the licensor has never
     entered.
2. Other uses, a competing product among them, may be licensed by agreement with the licensor. `NOTICE` gives the contact.
3. If no commit is made to the public repository for ten consecutive years, the licensor also licenses the code under Apache-2.0, in the
   version current at that time. `NOTICE` states this promise. The licence text itself is not edited.
4. Outside contributions are accepted only with a signed contributor licence agreement, so that the licensor holds the rights it needs
   to grant other terms.
5. The code is described as source-available, never as open source.

## Mainstream equivalent

Source-available licences with a non-compete clause are the usual choice of companies that publish their code but sell a product
built on it. The PolyForm licences (Shield, Small Business, Noncommercial) are standard texts written by licensing lawyers. The
Functional Source License (Sentry) and the Business Source License (MariaDB, formerly HashiCorp) do the same with a time limit. Those
two were weighed. Shield was chosen because the restriction should not lapse on a timer while an agreement is the intended way in. The
ten-year promise covers the case of an abandoned project. Selling other terms beside a public licence is ordinary dual licensing.

## Consequences

- Anyone may read, run, change and share the code for research, teaching, internal use and products that do not compete. A competing
  product needs an agreement.
- Shield is not an SPDX-listed licence, so `pyproject.toml` declares `LicenseRef-PolyForm-Shield-1.0.0`, and `web/package.json` points
  at `LICENSE`.
- The licence protects the code, not the method: the method is published in papers, and a reimplementation from them is not bound by
  it. What stays scarce is the data, the calibration and the operation.
- Dependencies must still be compatible. The dependency licence check (C45) keeps copyleft and unknown licences as reviewed exceptions.
  The AGPL-3.0 exception (`pymupdf`) must go before publication (issue [#389](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/389)), because AGPL's terms cannot be combined with Shield's
  non-compete clause in a distributed work.
