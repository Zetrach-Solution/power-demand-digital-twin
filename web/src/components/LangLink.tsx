import { Link, useLocation, type LinkProps } from "react-router-dom";

/** The shell's own address keys: the language and the fiscal year survive every navigation. */
const SHELL_KEYS = ["lang", "fy"] as const;

/** A router link that carries the shell's keys (?lang=, ?fy=) to the next route, so the language and the year survive navigation. An anchor (`#section`) stays at the end of the address. */
export function LangLink({ to, ...props }: LinkProps & { to: string }) {
  const { search } = useLocation();
  const q = new URLSearchParams(search);
  const carried = SHELL_KEYS.flatMap((k) => {
    const v = q.get(k);
    return v ? [`${k}=${encodeURIComponent(v)}`] : [];
  }).join("&");
  const at = to.indexOf("#");
  const path = at < 0 ? to : to.slice(0, at);
  const hash = at < 0 ? "" : to.slice(at);
  return <Link to={carried ? `${path}${path.includes("?") ? "&" : "?"}${carried}${hash}` : to} {...props} />;
}
