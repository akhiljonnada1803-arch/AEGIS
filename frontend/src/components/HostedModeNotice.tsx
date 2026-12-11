import React, { useEffect, useState } from "react";
import { CheckCircle2, ExternalLink, Info, Server, X } from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";

const DISMISS_KEY = "aegis_hosted_demo_notice_dismissed";
const GITHUB_URL = "https://github.com/akhiljonnada1803-arch/AEGIS";

function readDismissed(): boolean {
  try {
    return typeof window !== "undefined" && window.sessionStorage.getItem(DISMISS_KEY) === "1";
  } catch {
    return false;
  }
}

export const HostedModeNotice: React.FC = () => {
  const health = useAegisStore((s) => s.health);
  const [dismissed, setDismissed] = useState<boolean>(readDismissed);

  const mode = health?.orchestrator_mode?.trim().toLowerCase();
  const visible = Boolean(mode && mode !== "trueforge" && !dismissed);

  const handleDismiss = () => {
    setDismissed(true);
    try {
      window.sessionStorage.setItem(DISMISS_KEY, "1");
    } catch {
      // Ignore storage failures in restricted contexts
    }
  };

  useEffect(() => {
    if (!visible) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        handleDismiss();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [visible]);

  if (!visible) {
    return null;
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="trueforge-notice-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#14202a]/45 p-4 backdrop-blur-[4px]"
    >
      <div className="w-full max-w-xl overflow-hidden rounded-[20px] border border-[#d5e0d9] bg-[#fcfdfc] text-[#14202a] shadow-2xl">
        {/* Header */}
        <div
          className="flex items-center justify-between gap-3 border-b border-[#d5e0d9] px-5 py-3.5"
          style={{
            background:
              "radial-gradient(110% 130% at 100% 0%, rgba(191, 224, 196, 0.22), transparent 55%), linear-gradient(135deg, #234a3a 0%, #173327 100%)",
          }}
        >
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="grid h-7 w-7 place-items-center rounded-lg bg-white/15 text-[#bfe0c4]">
              <Server size={15} aria-hidden="true" />
            </span>
            <span
              id="trueforge-notice-title"
              className="text-sm font-semibold tracking-tight text-[#f3f7f8]"
            >
              TrueForge Integration
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-300/45 bg-amber-100/15 px-2.5 py-0.5 text-[11px] font-semibold tracking-wide text-amber-200">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-400" aria-hidden="true" />
              NOT CONNECTED
            </span>
          </div>

          <button
            type="button"
            onClick={handleDismiss}
            aria-label="Close TrueForge integration notice"
            className="grid h-8 w-8 flex-none place-items-center rounded-lg border border-transparent bg-transparent text-[#cde3d3] transition-colors hover:border-white/25 hover:bg-white/10 hover:text-white focus:outline-none focus:ring-2 focus:ring-[#bfe0c4]"
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        {/* Body */}
        <div className="space-y-4 px-5 py-4">
          <div className="space-y-1.5">
            <h2 className="m-0 text-base font-semibold leading-snug text-[#14202a]">
              TrueForge is not currently connected to this hosted demo.
            </h2>
            <p className="m-0 text-xs leading-relaxed text-[#4b5d54]">
              AEGIS currently runs on its Python reference execution pipeline, which supports
              incident investigation, evidence analysis, human approval, simulated remediation and
              recovery verification.
            </p>
          </div>

          <div className="space-y-2.5 rounded-[14px] border border-[#dde6e0] bg-[#f4f8f5] p-3.5 text-xs">
            <div className="flex items-start gap-2.5">
              <CheckCircle2
                size={15}
                aria-hidden="true"
                className="mt-0.5 flex-none text-emerald-600"
              />
              <div>
                <p className="m-0 font-semibold text-[#14202a]">Integration implementation</p>
                <p className="m-0 mt-0.5 leading-relaxed text-[#4b5d54]">
                  TrueForge runtime configuration, agent setup and MCP server integration have been
                  implemented.
                </p>
              </div>
            </div>

            <div className="flex items-start gap-2.5">
              <CheckCircle2
                size={15}
                aria-hidden="true"
                className="mt-0.5 flex-none text-emerald-600"
              />
              <div>
                <p className="m-0 font-semibold text-[#14202a]">Automated testing</p>
                <p className="m-0 mt-0.5 leading-relaxed text-[#4b5d54]">
                  99 Python deployment, integration and security tests passed, alongside 26 frontend
                  tests.
                </p>
              </div>
            </div>

            <div className="flex items-start gap-2.5">
              <Info
                size={15}
                aria-hidden="true"
                className="mt-0.5 flex-none text-[#234a3a]"
              />
              <div>
                <p className="m-0 font-semibold text-[#14202a]">Connection requirements</p>
                <p className="m-0 mt-0.5 leading-relaxed text-[#4b5d54]">
                  A configured TrueForge runtime, supported LLM provider, MCP endpoints and valid
                  credentials are required to activate the integration.
                </p>
              </div>
            </div>
          </div>

          <p className="m-0 rounded-[10px] border border-[#d2e4d8] bg-[#edf5ef] px-3 py-2 text-[11px] leading-relaxed text-[#1f4435]">
            Automated tests validate implementation and security behavior; live TrueForge
            connectivity on this hosted deployment has not yet been verified.
          </p>
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#dde6e0] bg-[#f4f8f5] px-5 py-3">
          <a
            href={GITHUB_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#1f4b38] underline decoration-[#9fc3ad] underline-offset-2 hover:text-[#143326]"
          >
            View TrueForge implementation on GitHub
            <ExternalLink size={12} aria-hidden="true" />
          </a>

          <button
            type="button"
            onClick={handleDismiss}
            className="rounded-[10px] bg-[#234a3a] px-3.5 py-1.5 text-xs font-semibold text-[#f3f7f8] shadow-sm transition-colors hover:bg-[#173327] focus:outline-none focus:ring-2 focus:ring-[#234a3a] focus:ring-offset-1"
          >
            Continue to Demo
          </button>
        </div>
      </div>
    </div>
  );
};
