import { useState } from "react";
import ApiDocsPanel from "./components/ApiDocsPanel";
import GeneratorPanel from "./components/GeneratorPanel";
import JobsPanel from "./components/JobsPanel";
import ProfilesPanel from "./components/ProfilesPanel";
import RegionsPanel from "./components/RegionsPanel";
import StationsPanel from "./components/StationsPanel";
import ValidatePanel from "./components/ValidatePanel";

type Tab = "generate" | "profiles" | "regions" | "stations" | "jobs" | "validate" | "api";

function Panel({ active, children }: { active: boolean; children: React.ReactNode }) {
  // Keep all panels mounted so their form/filter state survives tab switches.
  return <div style={{ display: active ? "block" : "none" }}>{children}</div>;
}

export default function App() {
  const [tab, setTab] = useState<Tab>("generate");
  const [profileRefreshTick, setProfileRefreshTick] = useState(0);
  const [selectedStations, setSelectedStations] = useState<string[]>([]);
  const [stationsCache, setStationsCache] = useState<import("./api").NemoStation[]>([]);

  return (
    <>
      <header>
        <h1>SynthAMP</h1>
        <span className="tagline">Syntetisk AMS-data — energi + spenning, FOL-grunnlag</span>
      </header>
      <nav>
        <button className={tab === "generate" ? "active" : ""} onClick={() => setTab("generate")}>
          Generér
        </button>
        <button className={tab === "profiles" ? "active" : ""} onClick={() => setTab("profiles")}>
          Profiler
        </button>
        <button className={tab === "regions" ? "active" : ""} onClick={() => setTab("regions")}>
          Regioner
        </button>
        <button className={tab === "stations" ? "active" : ""} onClick={() => setTab("stations")}>
          Stasjoner{selectedStations.length > 0 && ` (${selectedStations.length})`}
        </button>
        <button className={tab === "jobs" ? "active" : ""} onClick={() => setTab("jobs")}>
          Jobber
        </button>
        <button className={tab === "validate" ? "active" : ""} onClick={() => setTab("validate")}>
          Valider
        </button>
        <button className={tab === "api" ? "active" : ""} onClick={() => setTab("api")}>
          API
        </button>
      </nav>
      <main>
        <Panel active={tab === "generate"}>
          <GeneratorPanel
            profileRefreshTick={profileRefreshTick}
            selectedStations={selectedStations}
            stationsCache={stationsCache}
            onGoToStations={() => setTab("stations")}
            onGoToJobs={() => setTab("jobs")}
            onClearStations={() => setSelectedStations([])}
          />
        </Panel>
        <Panel active={tab === "stations"}>
          <StationsPanel
            active={tab === "stations"}
            selectedIds={selectedStations}
            onSelectionChange={setSelectedStations}
            onStationsLoaded={setStationsCache}
          />
        </Panel>
        <Panel active={tab === "profiles"}>
          <ProfilesPanel onProfileChanged={() => setProfileRefreshTick((t) => t + 1)} />
        </Panel>
        <Panel active={tab === "regions"}>
          <RegionsPanel onRegionChanged={() => setProfileRefreshTick((t) => t + 1)} />
        </Panel>
        <Panel active={tab === "jobs"}>
          <JobsPanel />
        </Panel>
        <Panel active={tab === "validate"}>
          <ValidatePanel />
        </Panel>
        <Panel active={tab === "api"}>
          <ApiDocsPanel />
        </Panel>
      </main>
    </>
  );
}
