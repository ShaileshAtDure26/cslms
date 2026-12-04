import { describe, expect, it } from "vitest";
import { bytes, humanize, slaTone } from "./format";

describe("format", () => {
  const now = new Date("2026-11-20T12:00:00Z");
  it("classifies SLA urgency", () => {
    expect(slaTone(null, now)).toBe("none");
    expect(slaTone("2026-11-20T11:59:00Z", now)).toBe("danger");
    expect(slaTone("2026-11-20T12:30:00Z", now)).toBe("warn");
    expect(slaTone("2026-11-20T15:00:00Z", now)).toBe("ok");
  });
  it("humanizes enum values", () => {
    expect(humanize("waiting_for_reporter")).toBe("Waiting for reporter");
    expect(humanize("qa")).toBe("QA");
    expect(humanize("pending_ccb")).toBe("Pending CCB");
  });
  it("formats sizes", () => {
    expect(bytes(512)).toBe("512 B");
    expect(bytes(2048)).toBe("2.0 KB");
  });
});

import { previewRisk } from "../../workspace/components/AnalysisPanel";
describe("risk preview mirrors server formula (REQ-04)", () => {
  it("matches backend examples", () => {
    expect(previewRisk({ schema_change: true, api_breaking_change: true, security_impact: "medium", new_third_party_deps: 1 })).toBe(85);
    expect(previewRisk({ schema_change: true, api_breaking_change: true, security_impact: "high", new_third_party_deps: 9 })).toBe(100);
    expect(previewRisk({ schema_change: false, api_breaking_change: false, security_impact: "low", new_third_party_deps: 10 })).toBe(30);
  });
});
