import { ProfileInfo, RegionEntry } from "../api";
import HelpIcon from "./HelpIcon";

export type MixState = {
  entries: RegionEntry[];
  prosumer_share: number;
  prosumer_kwh_per_day: number;
};

export default function RegionMixEditor({
  state,
  profiles,
  onChange,
}: {
  state: MixState;
  profiles: ProfileInfo[];
  onChange: (next: MixState) => void;
}) {
  const total = state.entries.reduce((s, e) => s + (e.weight || 0), 0) || 1;

  function setEntry(i: number, patch: Partial<RegionEntry>) {
    const next = [...state.entries];
    next[i] = { ...next[i], ...patch };
    onChange({ ...state, entries: next });
  }
  function removeEntry(i: number) {
    onChange({ ...state, entries: state.entries.filter((_, idx) => idx !== i) });
  }
  function addEntry() {
    const used = new Set(state.entries.map((e) => e.profile));
    const next = profiles.find((p) => !used.has(p.name)) ?? profiles[0];
    if (!next) return;
    onChange({ ...state, entries: [...state.entries, { profile: next.name, weight: 0.1 }] });
  }

  return (
    <div style={{ background: "var(--panel-2)", padding: 12, borderRadius: 4, marginBottom: 12 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 8 }}>
        <span style={{ fontSize: 12, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>
          Profil-miks
          <HelpIcon text="Hver lokasjon trekkes tilfeldig fra denne miksen iht. vekt. Vektene normaliseres automatisk så de summerer til 1." />
        </span>
        <button type="button" className="btn-secondary" onClick={addEntry} disabled={state.entries.length >= profiles.length}>
          + Legg til
        </button>
      </div>

      {state.entries.length === 0 && (
        <div style={{ color: "var(--muted)", fontSize: 13, marginBottom: 8 }}>Ingen profiler valgt — legg til minst én.</div>
      )}

      {state.entries.map((entry, i) => {
        const share = ((entry.weight || 0) / total) * 100;
        return (
          <div key={i} style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 6 }}>
            <select
              value={entry.profile}
              onChange={(e) => setEntry(i, { profile: e.target.value })}
              style={{ flex: 2, marginBottom: 0 }}
            >
              {profiles.map((p) => (
                <option key={p.name} value={p.name}>
                  {p.name}
                </option>
              ))}
            </select>
            <input
              type="number"
              min={0}
              step={0.05}
              value={entry.weight}
              onChange={(e) => setEntry(i, { weight: Number(e.target.value) })}
              style={{ flex: 1, marginBottom: 0 }}
            />
            <span style={{ width: 50, color: "var(--muted)", fontSize: 12, textAlign: "right" }}>{share.toFixed(0)}%</span>
            <button type="button" className="btn-secondary" onClick={() => removeEntry(i)} style={{ padding: "4px 10px" }}>
              ×
            </button>
          </div>
        );
      })}

      <div style={{ borderTop: "1px solid var(--border)", marginTop: 12, paddingTop: 12 }}>
        <label>
          Prosumer-andel
          <HelpIcon text="Andel av lokasjonene i miksen som får solproduksjon (A-) lagt på i tillegg til sin profil. F.eks. 0.3 = 30% har solcelle." />
        </label>
        <input
          type="number"
          min={0}
          max={1}
          step={0.05}
          value={state.prosumer_share}
          onChange={(e) => onChange({ ...state, prosumer_share: Number(e.target.value) })}
        />

        <label>
          Prosumer kWh/dag
          <HelpIcon text="Daglig produksjon per prosumer. Typisk 15-25 kWh/dag for et 5-8 kWp solanlegg i Norge." />
        </label>
        <input
          type="number"
          min={0}
          step={1}
          value={state.prosumer_kwh_per_day}
          onChange={(e) => onChange({ ...state, prosumer_kwh_per_day: Number(e.target.value) })}
        />
      </div>
    </div>
  );
}
