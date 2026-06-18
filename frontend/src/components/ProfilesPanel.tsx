import { useEffect, useState } from "react";
import { ProfileInfo, deleteProfile, listProfiles, trainProfile } from "../api";
import HelpIcon from "./HelpIcon";

export default function ProfilesPanel({ onProfileChanged }: { onProfileChanged: () => void }) {
  const [profiles, setProfiles] = useState<ProfileInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [name, setName] = useState("trent_profil_1");
  const [description, setDescription] = useState("");
  const [energyFile, setEnergyFile] = useState<File | null>(null);
  const [voltageFile, setVoltageFile] = useState<File | null>(null);

  async function refresh() {
    try {
      setProfiles(await listProfiles());
    } catch (e) {
      setError(String(e));
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function onTrain(e: React.FormEvent) {
    e.preventDefault();
    if (!energyFile && !voltageFile) {
      setError("Last opp minst én CSV (energi eller spenning)");
      return;
    }
    setBusy(true);
    setError(null);
    setSuccess(null);
    const fd = new FormData();
    fd.append("name", name);
    fd.append("description", description);
    if (energyFile) fd.append("energy_csv", energyFile);
    if (voltageFile) fd.append("voltage_csv", voltageFile);
    try {
      const result = await trainProfile(fd);
      setSuccess(`Profil "${name}" trent: ${JSON.stringify(result)}`);
      await refresh();
      onProfileChanged();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function onDelete(p: ProfileInfo) {
    if (p.source !== "trained") return;
    if (!confirm(`Slette profilen "${p.name}"?`)) return;
    await deleteProfile(p.name);
    await refresh();
    onProfileChanged();
  }

  return (
    <div className="grid-2">
      <div className="panel">
        <h2>Tren ny profil</h2>
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          Last opp dine sensitive AMS-filer for å ekstrahere et statistisk fingeravtrykk
          (døgnprofil, sesong, fordelinger). <strong>Filene leses i container, rådata lagres ikke.</strong>
        </p>
        <form onSubmit={onTrain}>
          <label>
            Profilnavn (slug)
            <HelpIcon text="Filsikkert navn som identifiserer den trente profilen, f.eks. 'utility_nord_household'. Vises i profil-lista og brukes for generering og validering." />
          </label>
          <input value={name} onChange={(e) => setName(e.target.value)} required />

          <label>
            Beskrivelse
            <HelpIcon text="Valgfri fritekst som forklarer hvor data kom fra eller hva profilen representerer. Vises i UI-lista." />
          </label>
          <input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="f.eks. Husholdning Sør-Norge" />

          <label>
            Energi-CSV (LOCATIONID, TIME, SERIE, READING, VOLUME)
            <HelpIcon text="Reell AMS-energifil i langt format. Brukes til å trekke ut døgnprofil, ukeprofil, sesongprofil, støynivå og reaktiv-ratio. Filen leses i container og rådata lagres aldri." />
          </label>
          <input type="file" accept=".csv,.txt" onChange={(e) => setEnergyFile(e.target.files?.[0] ?? null)} />

          <label>
            Spenning-CSV (LOCATIONID, TIME, L1_*, L2_*, L3_*, SYMMETRY)
            <HelpIcon text="Reell spenningsfil. Brukes for å estimere nominell spenning, spenningsspredning, fase-usymmetri og utfallsrate. Valgfri — kan trene kun på energi." />
          </label>
          <input type="file" accept=".csv,.txt" onChange={(e) => setVoltageFile(e.target.files?.[0] ?? null)} />

          <div className="btn-row">
            <button className="btn-primary" disabled={busy} type="submit">
              {busy ? "Trener..." : "Tren profil"}
            </button>
          </div>
        </form>
        {error && <div className="error">{error}</div>}
        {success && <div className="ok" style={{ fontSize: 13, marginTop: 8 }}>{success}</div>}
      </div>

      <div className="panel">
        <h2>Tilgjengelige profiler</h2>
        <table>
          <thead>
            <tr>
              <th>Navn</th>
              <th>
                Kilde
                <HelpIcon text="builtin = hardkodet i SynthAMP basert på typisk norsk forbruk. trained = ekstrahert fra opplastet CSV." />
              </th>
              <th>
                kWh/dag
                <HelpIcon text="Gjennomsnittlig daglig energiforbruk (A+) for profilen. Kan overstyres per generering." />
              </th>
              <th>
                Produksjon
                <HelpIcon text="Indikerer om profilen har egenprodusert energi (A-/eksport). Plusshus/solcelle = ja." />
              </th>
              <th>Beskrivelse</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {profiles.map((p) => (
              <tr key={p.name}>
                <td><code>{p.name}</code></td>
                <td>{p.source}</td>
                <td>{p.base_kwh_per_day.toFixed(1)}</td>
                <td>{p.has_production ? "ja" : "nei"}</td>
                <td>{p.description}</td>
                <td>
                  {p.source === "trained" && (
                    <button className="btn-secondary" onClick={() => onDelete(p)}>Slett</button>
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
