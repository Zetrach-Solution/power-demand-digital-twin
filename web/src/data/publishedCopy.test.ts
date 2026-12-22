import { spawnSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PUBLISHED_COPY } from "virtual:published-copy";
import { describe, expect, it } from "vitest";
import { readsMissing } from "../../scripts/copyReads";
import { COPY_DIR, parseCopyTexts, projectPython, readCopy } from "../../scripts/publishedCopy";
import { createI18n } from "@/i18n";
import type { Copy } from "./types";

// The build carries exactly the rows pub.product_copy holds from this tree (issue #1535; the Validator's ruling of 2026-11-17, point a). dt/publish/product_text.py
// published_rows() is called here on its own, not through the build's reader, and the two sets must be the same keys with the same texts.
const ROOT = join(__dirname, "../../..");
const servedRows = (): { key: string; lang: string; text: string }[] => {
  const code =
    "import sys, json; sys.path[:0] = [sys.argv[1]]; from dt.core import disclosure_rules as r; from dt.publish import product_text as p; " +
    "rows, held = p.published_rows(sys.argv[1] + '/docs/product/copy', r); sys.stdout.buffer.write(json.dumps(rows, ensure_ascii=False).encode('utf-8'))";
  const r = spawnSync(projectPython(), ["-I", "-c", code, ROOT], {
    encoding: "utf8",
    maxBuffer: 1 << 26,
    env: { ...process.env, PYTHONUTF8: "1" },
  });
  if (r.status !== 0) throw new Error(r.stderr);
  return JSON.parse(r.stdout);
};
const flat = (c: Copy) =>
  Object.entries(c)
    .flatMap(([stem, langs]) =>
      Object.entries(langs).flatMap(([lang, rows]) =>
        Object.entries(rows).map(([k, text]) => ({ key: `${stem}.${k}`, lang, text })),
      ),
    )
    .sort((a, b) => (a.key === b.key ? a.lang.localeCompare(b.lang) : a.key < b.key ? -1 : 1));

describe("the published copy the build carries", () => {
  it("is exactly the rows pub.product_copy holds from this tree", () => {
    const want = servedRows().sort((a, b) => (a.key === b.key ? a.lang.localeCompare(b.lang) : a.key < b.key ? -1 : 1));
    expect(want.length).toBeGreaterThan(1000);
    expect(flat(PUBLISHED_COPY)).toEqual(want);
  });
  it("keeps every placeholder as written: no figure is filled in at build time", () => {
    const texts = flat(PUBLISHED_COPY).map((r) => r.text);
    expect(texts.some((t) => t.includes("{kn:"))).toBe(true);
    expect(texts.some((t) => t.includes("{built}"))).toBe(true);
  });
  it("answers every copy row the page's code reads", () => {
    expect(readsMissing(join(__dirname, ".."), PUBLISHED_COPY)).toEqual([]);
  });
  it("the read check bites: a row the copy lacks is named", () => {
    const { workbench, ...rest } = PUBLISHED_COPY;
    const without = { ...rest, workbench: { en: {}, ja: {} } } as Copy;
    expect(workbench).toBeDefined();
    expect(readsMissing(join(__dirname, ".."), without).some((m) => m.endsWith(": Status bar, claim"))).toBe(true);
  });
  it("carries no held-back row", () => {
    const bundled = new Set(flat(PUBLISHED_COPY).map((r) => `${r.key} ${r.lang}`));
    const held = readCopy().held;
    expect(held.length).toBeGreaterThan(100);
    for (const r of held) expect(bundled.has(`${r.key} ${r.lang}`), r.key).toBe(false);
  });
  it("stops the build wherever the reader stops", () => {
    const tree = () => {
      const dir = mkdtempSync(join(tmpdir(), "copy-"));
      cpSync(COPY_DIR, dir, { recursive: true });
      return dir;
    };
    // A copy file in neither stem list.
    const unruled = tree();
    writeFileSync(join(unruled, "unruled-page.md"), "| Key | EN |\n|---|---|\n| Some row | Some text |\n");
    expect(() => readCopy(unruled)).toThrow(/neither COPY_PUBLISHED_STEMS nor COPY_HELD_BACK_STEMS/);
    // A text calling the site an internal preview, in a published file.
    const preview = tree();
    const shell = join(preview, "shell.md");
    writeFileSync(
      shell,
      `${readFileSync(shell, "utf8")}\n| Key | EN |\n|---|---|\n| Probe row | An internal preview |\n`,
    );
    expect(() => readCopy(preview)).toThrow(/internal preview/);
  });
});

// scripts/strings-from-docs.mjs reads every pinned file through parseCopyTexts, so what it serves is what the one reader reads, and it refuses what the reader refuses
// (backlog row 38: it used to drop a key longer than 80 characters, a key the reader kept).
describe("the served strings' reader", () => {
  const file = (en: Record<string, string>, ja: Record<string, string>) =>
    [
      "| Key | EN |",
      "|---|---|",
      ...Object.entries(en).map(([k, v]) => `| ${k} | ${v} |`),
      "",
      "JA UI copy:",
      "",
      "```text",
      ...Object.entries(ja).map(([k, v]) => `| ${k} | ${v} |`),
      "```",
      "",
    ].join("\n");
  it("reads a key at the limit, and skips a table that is not copy", () => {
    const at = "k".repeat(80);
    const prose = `| Where | Note |\n|---|---|\n| ${"p".repeat(120)} | a prose cell |\n\n`;
    expect(parseCopyTexts({ "t.md": prose + file({ [at]: "x" }, { [at]: "y" }) })).toEqual({
      "t.md": { en: { [at]: "x" }, ja: { [at]: "y" } },
    });
  });
  it("refuses every key over the limit, naming each, in every file", () => {
    const en = "e".repeat(81);
    const ja = "j".repeat(90);
    const run = () =>
      parseCopyTexts({ "a.md": file({ [en]: "x" }, { A: "y" }), "b.md": file({ B: "x" }, { [ja]: "y" }) });
    expect(run).toThrow(/at most 80 characters/);
    expect(run).toThrow(new RegExp(`a\\.md, line 3: the English key '${en}' \\(81 characters\\)`));
    expect(run).toThrow(new RegExp(`b\\.md, line 8: the Japanese key '${ja}' \\(90 characters\\)`));
  });
});

describe("the words a page is drawn with", () => {
  const rows = (stem: string, prefix: string) =>
    Object.keys(PUBLISHED_COPY[stem]!.en).filter((k) => k.startsWith(prefix) && !k.endsWith("_one"));
  it("carry the status-bar claim and the inspector's tab labels in both languages, whatever the served copy holds", () => {
    const tabs = rows("workbench", "Inspector, tab, ");
    expect(tabs.length).toBeGreaterThanOrEqual(4);
    for (const lang of ["en", "ja"] as const) {
      const i18n = createI18n(PUBLISHED_COPY, {}, lang);
      for (const key of ["Status bar, claim", ...tabs]) {
        expect(i18n.exists(key, { ns: "workbench" }), `${key} (${lang})`).toBe(true);
        expect(i18n.t(key, { ns: "workbench" })).toBe(PUBLISHED_COPY["workbench"]![lang]![key]);
      }
    }
  });
  it("fall back to the other language for a row one language lacks, and to a visible placeholder only for a row both lack", () => {
    const copy: Copy = {
      shell: {
        en: { "Only English": "In English", Both: "Both, EN" },
        ja: { "Only Japanese": "JA text", Both: "Both, JA" },
      },
    };
    const en = createI18n(copy, {}, "en");
    const ja = createI18n(copy, {}, "ja");
    expect(en.t("Both", { ns: "shell" })).toBe("Both, EN");
    expect(ja.t("Both", { ns: "shell" })).toBe("Both, JA");
    expect(ja.t("Only English", { ns: "shell" })).toBe("In English");
    expect(en.t("Only Japanese", { ns: "shell" })).toBe("JA text");
    expect(en.exists("Only Japanese", { ns: "shell" })).toBe(true);
    expect(en.t("In neither", { ns: "shell" })).toBe("[missing copy: In neither]");
    expect(ja.t("In neither", { ns: "shell" })).toBe("[missing copy: In neither]");
  });
});
