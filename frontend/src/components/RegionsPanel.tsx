import { useEffect, useState } from "react";
import { ProfileInfo, RegionInfo, deleteRegion, listProfiles, listRegions, saveRegion } from "../api";
import HelpIcon from "./HelpIcon";
import RegionMixEditor, { MixState } from "./RegionMixEditor";

const EMPTY_MIX: MixState = {
  entries: [{ profile: "household", weight: 1.0 }],
  prosumer_share: 0.0,
  prosumer_kwh_per_day: 20.0,
};

export default function RegionsPanel({ onRegionChanged }: { onRegionChanged: () => void }) {
  const [profiles, setProfiles] = useState<ProfileInfo[]>([]);
  const [regions, setRegions] = useState<RegionInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [name, setName] = useState("min_region");
  const [description, setDescription] = useState("");
  const [mix, setMix] = useState<MixState>(EMPTY_MIX);

  async function refresh() {
    try {
      setRegions(await listRegions());
    } catch (e) {
      setError(String(e));
    }
  }

  useEffect(() => {
    listProfiles().then(setProfiles).catch((e) => setError(String(e)));
    refresh();
  }, []);

  function loadFrom(r: RegionInfo) {
    setName(r.source === "builtin" ? `${r.name}_kopi` : r.name);
    setDescription(r.description);
    setMix({
      entries: r.entries.map((e) => ({ ...e })),
      prosumer_share: r.prosumer_share,
      prosumer_kwh_per_day: r.prosumer_kwh_per_day,
    });
  }

  async function onSave(e: React.FormEvent) {
    e.preventDefault();
    if (mix.entries.length === 0) {
      setError("Legg til minst én profil i miksen");
      return;
    }
    setBusy(true);
    setError(null);
    setSuccess(null);
    try {
      const saved = await saveRegion({
        name,
        description,
        entries: mix.entries,
        prosumer_share: mix.prosumer_share,
        prosumer_kwh_per_day: mix.prosumer_kwh_per_day,
      });
      setSuccess(`Region "${saved.name}" lagret`);
      await refresh();
      onRegionChanged();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function onDelete(r: RegionInfo) {
    if (r.source !== "custom") return;
    if (!confirm(`Slette regionen "${r.name}"?`)) return;
    await deleteRegion(r.name);
    await refresh();
    onRegionChanged();
  }

  return (
    <div className="grid-2">
      <div className="panel">
        <h2>Ny / endre region</h2>
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          Lag en miks som speiler et nettområde — kombiner profiler med vekter og en valgfri prosumer-andel.
        </p>
        <form onSubmit={onSave}>
          <label>
            Navn
            <HelpIcon text="Filsikkert navn (a-z, 0-9, underscore/bindestrek). Brukes som regionnavn i generator-API." />
          </label>
          <input value={name} onChange={(e) => setName(e.target.value)} pattern="^[a-zA-Z0-9_\-]+$" required />

          <label>
            Beskrivelse
            <HelpIcon text="Fritekst som forklarer hva regionen representerer. Vises i lista." />
          </label>
          <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="f.eks. Vinterby Vest med 30% solceller" />

          <RegionMixEditor state={mix} profiles={profiles} onChange={setMix} />

          <div className="btn-row">
            <button className="btn-primary" type="submit" disabled={busy}>
              {busy ? "Lagrer..." : "Lagre region"}
            </button>
          </div>
        </form>
        {error && <div className="error">{error}</div>}
        {success && <div className="ok" style={{ fontSize: 13, marginTop: 8 }}>{success}</div>}
      </div>

      <div className="panel">
        <h2>Tilgjengelige regioner</h2>
        <table>
          <thead>
            <tr>
              <th>Navn</th>
              <th>Kilde</th>
              <th>Profiler</th>
              <th>Prosumer</th>
              <th>Beskrivelse</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {regions.map((r) => (
              <tr key={r.name}>
                <td><code>{r.name}</code></td>
                <td>{r.source}</td>
                <td style={{ fontSize: 12 }}>
                  {r.entries.map((e) => `${e.profile} (${Math.round((e.weight / (r.entries.reduce((s, x) => s + x.weight, 0) || 1)) * 100)}%)`).join(", ")}
                </td>
                <td>{(r.prosumer_share * 100).toFixed(0)}%</td>
                <td>{r.description}</td>
                <td>
                  <button className="btn-secondary" onClick={() => loadFrom(r)} style={{ marginRight: 4 }}>
                    Last
                  </button>
                  {r.source === "custom" && (
                    <button className="btn-secondary" onClick={() => onDelete(r)}>Slett</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
