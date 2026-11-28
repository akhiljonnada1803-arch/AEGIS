import React from "react";
import { ApprovalQueue } from "./ApprovalQueue";
import { EventStream } from "./EventStream";
import { IncidentPanel } from "./IncidentPanel";
import { InvestigationPanel } from "./InvestigationPanel";
import { OverviewAnalytics } from "./OverviewAnalytics";

interface OverviewScreenProps {
  topologySection: React.ReactNode;
}

export const OverviewScreen: React.FC<OverviewScreenProps> = ({ topologySection }) => (
  <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
    <OverviewAnalytics />

    <div className="grid-topology-row">
      {topologySection}
      <IncidentPanel />
    </div>

    <div className="grid-2col-wide">
      <InvestigationPanel />
      <ApprovalQueue />
    </div>

    <EventStream />
  </div>
);
