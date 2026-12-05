import { describe, it, expect, beforeEach } from "vitest";
import { render } from "@testing-library/react";
import { InvestigationPanel } from "../components/InvestigationPanel";
import { useAegisStore } from "../store/useAegisStore";

describe("Frontend XSS rendering safety (AEGIS-AUD-001)", () => {
  const scriptPayload = "<script>alert('xss')</script>";
  const imgPayload = "<img src=x onerror=alert(1)>";
  const attrPayload = '" onmouseover="alert(2)';

  beforeEach(() => {
    useAegisStore.setState({
      selectedIncidentId: "INC-XSS-001",
      selectedIncidentDetail: {
        id: "INC-XSS-001",
        scenario: "bad_deploy",
        source: "gateway",
        status: "investigating",
        execution_mode: "simulated",
        metadata: {
          service: "checkout-api",
          alert_name: "5xx_spike",
          description: `Alert ${scriptPayload} ${attrPayload}`,
          triggered_at: "2026-12-05T12:00:00Z",
        },
        evidence: [
          {
            source: "logs",
            timestamp: "2026-12-05T12:00:05Z",
            provenance: "observed",
            corroborating: true,
            description: `Evidence ${imgPayload}`,
          },
        ],
        hypotheses: [
          {
            id: "H1",
            label: `Hypothesis ${scriptPayload} ${imgPayload}`,
            confidence: 0.9,
            eliminated: false,
            provenance: "unconfirmed",
          },
        ],
        timeline: [],
        remediation_proposal: null,
        verification: null,
      } as any,
      approvals: [],
    });
  });

  it("renders script, img onerror, and attribute-breaking payloads as literal text without DOM injection", () => {
    const { container } = render(<InvestigationPanel />);

    expect(container.querySelectorAll("script").length).toBe(0);
    expect(container.querySelectorAll("img").length).toBe(0);
    expect(container.querySelectorAll("[onmouseover]").length).toBe(0);

    const text = container.textContent ?? "";
    expect(text).toContain(scriptPayload);
    expect(text).toContain(imgPayload);
    expect(text).toContain(attrPayload);
  });
});
