import { useCallback } from "react";
import { api, unwrap } from "../../api/client";
import { useResource } from "../hooks";
import { Icon } from "../icons";
import { translate } from "../i18n";
import { Failure } from "../parts";

/**
 * What each render backend draws on this deployment.
 *
 * Remotion and HyperFrames are both first-class; they differ in what they draw, not in whether
 * they are "reduced" (plan §27). The list is the workers' own advertisement, so the owner sees a
 * backend that is missing here instead of finding out when a package is refused.
 */
export function RendererCapabilities() {
  const options = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/studio/renderers")), []),
    false,
  );
  const renderers = options.data?.renderers ?? [];

  return (
    <section className="panel mt-4">
      <h3 className="m-0 flex items-center gap-2">
        <Icon name="clapper" size={19} />
        {translate("Renderer yang tersedia")}
      </h3>
      <p className="muted">
        {translate("Auto memilih renderer yang bisa menggambar kebutuhan video ini. Kedua renderer setara sebagai pilihan produksi; daftar di bawah berasal dari worker yang sedang hidup.")}
      </p>
      {options.error && <Failure error={options.error} />}
      {!options.data && !options.error && (
        <p className="loading" role="status">
          {translate("Memuat renderer…")}
        </p>
      )}
      {renderers.map((option) => (
        <article key={option.name} className="mt-3">
          <p className="m-0 flex items-center gap-2">
            <strong translate="no">{option.name}</strong>
            <span className={option.available ? "badge good" : "badge warn"} role="status">
              {option.available ? translate("siap") : translate("tidak tersedia di worker")}
            </span>
          </p>
          <p className="muted m-0">
            {option.available
              ? option.features.length
                ? translate("{features} fitur, {templates} template 3D", { features: option.features.length, templates: option.templates.length })
                : translate("Fitur belum dilaporkan worker ini.")
              : translate("Pilih renderer lain atau Auto sampai worker dengan renderer ini hidup.")}
          </p>
          {option.features.length > 0 && (
            <details>
              <summary>{translate("Fitur dan template")}</summary>
              <p translate="no" className="muted m-0">
                {option.features.join(" · ")}
              </p>
              {option.templates.length > 0 && (
                <p translate="no" className="muted m-0">
                  {option.templates.join(" · ")}
                </p>
              )}
            </details>
          )}
        </article>
      ))}
    </section>
  );
}
