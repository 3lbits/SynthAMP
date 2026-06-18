import { useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ProfileInfo, ValidationResult, listProfiles, validate } from "../api";
import HelpIcon from "./HelpIcon";

const today = new Date();
const oneWeekAgo = new Date(today.getTime() - 7 * 86400_000);

function isoLocal(d: Date): string {
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export default function ValidatePanel() {
  const [profiles, setProfiles] = useState<ProfileInfo[]>([]);
  const [profile, setProfile] = useState("household");
  const [locations, setLocations] = useState(50);
  const [start, setStart] = useState(isoLocal(oneWeekAgo));
  const [end, setEnd] = useState(isoLocal(today));
  const [energyFile, setEnergyFile] = useState<File | null>(null);
  const [voltageFile, setVoltageFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ValidationResult | null>(null);

  useEffect(() => {
    listProfiles().then(setProfiles).catch((e) => setError(String(e)));
  }, []);

  async function onValidate(e: React.FormEvent) {
    e.preventDefault();
    if (!energyFile) {
      setError("Energi-CSV må lastes opp");
      return;
    }
    setBusy(true);
    setError(null);
    const fd = new FormData();
    fd.append("energy_csv", energyFile);
    if (voltageFile) fd.append("voltage_csv", voltageFile);
    fd.append("profile", profile);
    fd.append("locations", String(locations));
    fd.append("start", start);
    fd.append("end", end);
    try {
      setResult(await validate(fd));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid-2">
      <div className="panel">
        <h2>Valider syntetisk mot referanse</h2>
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          Generer syntetisk data med valgt profil, og sammenlign mot den opplastede referansen.
          KS-statistikk &lt; 0.1 indikerer godt samsvar.
        </p>
        <form onSubmit={onValidate}>
          <label>
            Profil
            <HelpIcon text="Profilen som brukes for å generere syntetisk data. Velg en trent profil (fra Profiler-fanen) for sammenligning mot dens kildedata." />
          </label>
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            {profiles.map((p) => (
              <option key={p.name} value={p.name}>
                {p.name} ({p.source})
              </option>
            ))}
          </select>

          <div className="row">
            <div>
              <label>
                Lokasjoner
                <HelpIcon text="Antall syntetiske lokasjoner som genereres for valideringen. Flere gir mer stabile KS-statistikker." />
              </label>
              <input type="number" min={1} value={locations} onChange={(e) => setLocations(Number(e.target.value))} />
            </div>
            <div>
              <label>
                Seed
                <HelpIcon text="Tilfeldighetsfrø for syntetisk data. Bruk samme verdi for reproduserbare valideringskjøringer." />
              </label>
              <input type="number" defaultValue={42} />
            </div>
          </div>

          <div className="row">
            <div>
              <label>
                Start
                <HelpIcon text="Starttidspunkt for syntetisk data som sammenlignes mot referansen." />
              </label>
              <input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} />
            </div>
            <div>
              <label>
                Slutt
                <HelpIcon text="Sluttidspunkt (eksklusiv). Bør dekke et tidsrom som ligner referansens egen periode." />
              </label>
              <input type="datetime-local" value={end} onChange={(e) => setEnd(e.target.value)} />
            </div>
          </div>

          <label>
            Energi-CSV (referanse)
            <HelpIcon text="Den ekte energi-CSV-en du vil måle syntetisk data mot. Må ha LOCATIONID, TIME, SERIE, VOLUME." />
          </label>
          <input type="file" accept=".csv" onChange={(e) => setEnergyFile(e.target.files?.[0] ?? null)} required />

          <label>
            Spenning-CSV (referanse, valgfri)
            <HelpIcon text="Valgfri spennings-referanse. Hvis lastet opp kjøres også KS-test på spenningsfordelingen." />
          </label>
          <input type="file" accept=".csv" onChange={(e) => setVoltageFile(e.target.files?.[0] ?? null)} />

          <div className="btn-row">
            <button className="btn-primary" type="submit" disabled={busy}>
              {busy ? "Validerer..." : "Kjør validering"}
            </button>
          </div>
        </form>
        {error && <div className="error">{error}</div>}
      </div>

      <div className="panel">
        <h2>Resultat</h2>
        {result ? (
          <>
            <div className="summary">
              <div className="metric">
                <div className="label">
                  Energi KS-stat
                  <HelpIcon text="Kolmogorov-Smirnov-statistikk på energifordeling (VOLUME). Måler største avstand mellom de to kumulative fordelingsfunksjonene. 0 = identisk, 1 = ingen overlapp. <0.1 er godt samsvar." />
                </div>
                <div className="value">{result.energy_ks_stat.toFixed(3)}</div>
              </div>
              <div className="metric">
                <div className="label">
                  Energi KS p-verdi
                  <HelpIcon text="Sannsynligheten for at de to fordelingene egentlig er like, gitt observert KS-stat. Høy p (>0.05) betyr at vi ikke kan avvise at de er like." />
                </div>
                <div className="value">{result.energy_ks_pvalue.toExponential(2)}</div>
              </div>
              <div className="metric">
                <div className="label">
                  Spenning KS-stat
                  <HelpIcon text="Tilsvarende KS-statistikk for L_AVG-spenningsmålinger (alle tre faser). Vises kun hvis spenning-CSV ble lastet opp." />
                </div>
                <div className="value">{result.voltage_ks_stat?.toFixed(3) ?? "—"}</div>
              </div>
              <div className="metric">
                <div className="label">
                  Døgnprofil-korrelasjon
                  <HelpIcon text="Pearson-korrelasjon (-1..1) mellom 24-timersprofilen til syntetisk og reell data. Nær 1 betyr at morgentopp/kveldstopp/nattslapp har samme form." />
                </div>
                <div className="value">{result.hourly_profile_correlation.toFixed(3)}</div>
              </div>
            </div>
            <div className="notes" style={{ marginTop: 16 }}>
              <ul>
                {result.notes.map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </div>

            {result.hourly_profile?.length > 0 && (
              <div style={{ marginTop: 24 }}>
                <h3 style={{ fontSize: 14, marginBottom: 4 }}>
                  Døgnprofil — syntetisk vs referanse
                  <HelpIcon text="Snitt A+-forbruk per time på døgnet (0–23). Jo mer kurvene overlapper, desto bedre treffer formen — det er denne likheten døgnprofil-korrelasjonen måler." />
                </h3>
                <ResponsiveContainer width="100%" height={220}>
                  <LineChart data={result.hourly_profile} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                    <CartesianGrid stroke="#2a3441" strokeDasharray="3 3" />
                    <XAxis dataKey="hour" stroke="#8390a0" tick={{ fontSize: 11 }} />
                    <YAxis stroke="#8390a0" tick={{ fontSize: 11 }} />
                    <Tooltip
                      contentStyle={{ background: "#1d2530", border: "1px solid #2a3441" }}
                      labelFormatter={(h) => `Kl. ${String(h).padStart(2, "0")}:00`}
                      formatter={(v: number) => `${v.toFixed(3)} kWh`}
                    />
                    <Legend verticalAlign="top" height={28} />
                    <Line type="monotone" dataKey="real" name="Referanse" stroke="#f0a155" dot={false} strokeWidth={2} />
                    <Line type="monotone" dataKey="synth" name="Syntetisk" stroke="#5fd2c7" dot={false} strokeWidth={2} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            )}

            {result.energy_distribution?.length > 0 && (
              <div style={{ marginTop: 24 }}>
                <h3 style={{ fontSize: 14, marginBottom: 4 }}>
                  Energifordeling (A+)
                  <HelpIcon text="Tetthetsfordeling av forbruk per time. KS-statistikken er den største avstanden mellom disse fordelingene — jo mer arealet overlapper, desto lavere KS." />
                </h3>
                <ResponsiveContainer width="100%" height={200}>
                  <AreaChart data={result.energy_distribution} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                    <defs>
                      <linearGradient id="gReal" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#f0a155" stopOpacity={0.45} />
                        <stop offset="100%" stopColor="#f0a155" stopOpacity={0.05} />
                      </linearGradient>
                      <linearGradient id="gSynth" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#5fd2c7" stopOpacity={0.45} />
                        <stop offset="100%" stopColor="#5fd2c7" stopOpacity={0.05} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid stroke="#2a3441" strokeDasharray="3 3" />
                    <XAxis dataKey="bin" stroke="#8390a0" tick={{ fontSize: 11 }} tickFormatter={(v: number) => v.toFixed(1)} />
                    <YAxis stroke="#8390a0" tick={{ fontSize: 11 }} />
                    <Tooltip
                      contentStyle={{ background: "#1d2530", border: "1px solid #2a3441" }}
                      labelFormatter={(b: number) => `~${b.toFixed(2)} kWh`}
                      formatter={(v: number) => v.toFixed(4)}
                    />
                    <Legend verticalAlign="top" height={28} />
                    <Area type="monotone" dataKey="real" name="Referanse" stroke="#f0a155" fill="url(#gReal)" strokeWidth={2} />
                    <Area type="monotone" dataKey="synth" name="Syntetisk" stroke="#5fd2c7" fill="url(#gSynth)" strokeWidth={2} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}

            {result.voltage_distribution?.length > 0 && (
              <div style={{ marginTop: 24 }}>
                <h3 style={{ fontSize: 14, marginBottom: 4 }}>
                  Spenningsfordeling (L_AVG)
                  <HelpIcon text="Tetthetsfordeling av fase-snittspenning (L1/L2/L3_AVG). Brukes til spennings-KS-statistikken." />
                </h3>
                <ResponsiveContainer width="100%" height={200}>
                  <AreaChart data={result.voltage_distribution} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                    <defs>
                      <linearGradient id="gRealV" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#f0a155" stopOpacity={0.45} />
                        <stop offset="100%" stopColor="#f0a155" stopOpacity={0.05} />
                      </linearGradient>
                      <linearGradient id="gSynthV" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#5fd2c7" stopOpacity={0.45} />
                        <stop offset="100%" stopColor="#5fd2c7" stopOpacity={0.05} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid stroke="#2a3441" strokeDasharray="3 3" />
                    <XAxis dataKey="bin" stroke="#8390a0" tick={{ fontSize: 11 }} tickFormatter={(v: number) => v.toFixed(0)} />
                    <YAxis stroke="#8390a0" tick={{ fontSize: 11 }} />
                    <Tooltip
                      contentStyle={{ background: "#1d2530", border: "1px solid #2a3441" }}
                      labelFormatter={(b: number) => `~${b.toFixed(1)} V`}
                      formatter={(v: number) => v.toFixed(4)}
                    />
                    <Legend verticalAlign="top" height={28} />
                    <Area type="monotone" dataKey="real" name="Referanse" stroke="#f0a155" fill="url(#gRealV)" strokeWidth={2} />
                    <Area type="monotone" dataKey="synth" name="Syntetisk" stroke="#5fd2c7" fill="url(#gSynthV)" strokeWidth={2} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </>
        ) : (
          <p style={{ color: "var(--muted)" }}>Last opp referanse og kjør for å se KS-statistikk og kommentarer.</p>
        )}
      </div>
    </div>
  );
}
