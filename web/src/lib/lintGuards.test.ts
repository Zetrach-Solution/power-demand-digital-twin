import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

// The lint rules that keep HTML strings out of the page (web/eslint.config.js; #1688): each sink in a first-party file is one error, so removing a rule fails here.
const eslint = new ESLint({ cwd: fileURLToPath(new URL("../..", import.meta.url)) });
const errors = async (code: string, file = "src/lib/probe.tsx") => {
  const [result] = await eslint.lintText(code, { filePath: file });
  return result!.messages.filter((m) => m.severity === 2).map((m) => m.ruleId);
};

describe("the lint guards against HTML sinks", () => {
  it.each([
    ["dangerouslySetInnerHTML", "export const A = (h: string) => <p dangerouslySetInnerHTML={{ __html: h }} />;"],
    ["innerHTML", "export const f = (e: HTMLElement, h: string) => { e.innerHTML = h; };"],
    ["outerHTML", "export const f = (e: HTMLElement, h: string) => { e.outerHTML = h; };"],
    ["insertAdjacentHTML", 'export const f = (e: HTMLElement, h: string) => e.insertAdjacentHTML("beforeend", h);'],
    ["document.write", "export const f = (h: string) => document.write(h);"],
    ["document.writeln", "export const f = (h: string) => document.writeln(h);"],
    ["a raw target attribute", 'export const A = () => <a href="https://example.org" target="_blank">x</a>;'],
  ])("refuses %s", async (_, code) => {
    expect(await errors(code)).toEqual(["no-restricted-syntax"]);
  });
  it.each([
    ["no-script-url", 'export const u = "javascript:void(0)";'],
    ["no-implied-eval", 'export const f = () => setTimeout("go()", 1);'],
    ["no-new-func", 'export const f = new Function("return 1");'],
  ])("refuses what %s names", async (rule, code) => {
    expect(await errors(code)).toEqual([rule]);
  });
  it("lets ExternalLink, and only it, write the target attribute", async () => {
    const link = 'export const A = () => <a href="https://example.org" target="_blank">x</a>;';
    expect(await errors(link, "src/components/ExternalLink.tsx")).toEqual([]);
  });
  it("leaves text rendered as text alone", async () => {
    expect(await errors("export const A = (t: string) => <p>{t}</p>;")).toEqual([]);
  });
});
