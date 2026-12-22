import { useTranslation } from "react-i18next";
import { useBuild } from "@/data/hooks";
import { cardCaveat } from "@/lib/caveat";

/**
 * What the headroom value is, and its limits: the full caveat with the build's date, the line that a connection is decided by the utility's study, and how this value differs from a utility's
 * available capacity. It is the strip's one place for them (the link at the strip's right end opens it); the Headroom tab repeats none of it. The claim is the one the served record names
 * (`claimId`), looked up in the `claims` copy namespace; with no record yet, or no such claim there, none is shown.
 */
export function HeadroomLimits({ claimId }: { claimId: string | undefined }) {
  const { t, i18n } = useTranslation("headroom");
  const build = useBuild().data;
  const caveat = build ? cardCaveat(t, build.builtAt).more : null;
  const claim =
    claimId && i18n.exists(`${claimId}.text`, { ns: "claims" }) ? t(`${claimId}.text`, { ns: "claims" }) : null;
  const sentences = i18n.exists("Differs, text", { ns: "headroom" })
    ? (t("Differs, text").match(/[^.。]+(?:[.。]|$)/g) ?? [])
    : [];
  return (
    <div className="space-y-2" data-testid="headroom-limits">
      {caveat ? <p data-testid="caveat-rest">{caveat}</p> : claim && <p data-testid="claim-text">{claim}</p>}
      {i18n.exists("Headroom, connection study", { ns: "headroom" }) && (
        <p data-testid="connection-study">{t("Headroom, connection study")}</p>
      )}
      {sentences.length > 0 && i18n.exists("Differs, heading", { ns: "headroom" }) && (
        <div data-testid="differs">
          <p className="font-medium">{t("Differs, heading")}</p>
          <ul className="mt-1 list-disc space-y-1 pl-4 text-mute" data-testid="differs-text">
            {sentences.map((x) => (
              <li key={x}>{x.trim()}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
