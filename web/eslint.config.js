import js from "@eslint/js";
import globals from "globals";
import reactHooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

// No string reaches an HTML sink, and one component owns every new-tab link (ASVS 5.0 V3.2.2, V1.2.2; #1688). Text is rendered as React text nodes; an external link is
// src/components/ExternalLink.tsx, which checks the scheme. Tests may build markup to inspect it.
const HTML_SINKS = [
  {
    selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
    message: "html-sink: no dangerouslySetInnerHTML; render the text as React elements (ASVS V3.2.2).",
  },
  {
    selector: "AssignmentExpression > MemberExpression.left[property.name=/^(innerHTML|outerHTML)$/]",
    message: "html-sink: no assignment to innerHTML or outerHTML; build DOM nodes or React elements (ASVS V3.2.2).",
  },
  {
    selector: "CallExpression[callee.property.name='insertAdjacentHTML']",
    message: "html-sink: no insertAdjacentHTML; build DOM nodes or React elements (ASVS V3.2.2).",
  },
  {
    selector: "CallExpression[callee.object.name='document'][callee.property.name=/^write(ln)?$/]",
    message: "html-sink: no document.write or document.writeln (ASVS V3.2.2).",
  },
];
const NEW_TAB = {
  selector: "JSXAttribute[name.name='target']",
  message:
    "external-link: a link that opens a new tab is <ExternalLink> (src/components/ExternalLink.tsx), which checks its scheme (ASVS V1.2.2).",
};
// The router is the address's one writer (#1719): a write behind it is lost at the next store write. src/auth/session.ts, which rewrites the address on the OIDC
// callback, is the one exception.
const ROUTER_ADDRESS = {
  selector: "MemberExpression[property.name=/^(replaceState|pushState)$/]",
  message: "router-address: write the address through the router's setSearchParams/navigate",
};
const SRC = ["src/**/*.{ts,tsx}"];
const TESTS = ["src/**/*.test.{ts,tsx}"];
const EXTERNAL_LINK = "src/components/ExternalLink.tsx";
const SESSION = "src/auth/session.ts";
const SCRIPT_RULES = { "no-script-url": "error", "no-implied-eval": "error", "no-new-func": "error" };

export default tseslint.config(
  { ignores: ["dist", "dist-scale", "scale-results", "node_modules", "test-results", "playwright-report"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  { files: ["scripts/**/*.mjs"], languageOptions: { globals: { ...globals.node } } },
  {
    files: ["**/*.{ts,tsx}"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    plugins: { "react-hooks": reactHooks },
    rules: { ...reactHooks.configs.recommended.rules, "@typescript-eslint/no-explicit-any": "error" },
  },
  {
    files: SRC,
    ignores: [...TESTS, EXTERNAL_LINK, SESSION],
    rules: { ...SCRIPT_RULES, "no-restricted-syntax": ["error", ...HTML_SINKS, NEW_TAB, ROUTER_ADDRESS] },
  },
  { files: [SESSION], rules: { ...SCRIPT_RULES, "no-restricted-syntax": ["error", ...HTML_SINKS, NEW_TAB] } },
  { files: [EXTERNAL_LINK], rules: { ...SCRIPT_RULES, "no-restricted-syntax": ["error", ...HTML_SINKS] } },
);
