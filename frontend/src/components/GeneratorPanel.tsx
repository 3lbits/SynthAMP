import { useEffect, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  DownloadFormat,
  GenerateRequest,
  GenerateSummary,
  NemoStation,
  PreviewResponse,
  ProfileInfo,
  RegionInfo,
  StationConstraint,
  createJob,
  downloadKind,
  generatePreview,
  generateSummary,
  listProfiles,
  listRegions,
} from "../api";
import HelpIcon from "./HelpIcon";
import RegionMixEditor, { MixState } from "./RegionMixEditor";

/**
 * Guess MW-grenser per stasjon based on NEMO metadata.
 *
 * Preferred: installed_capacity_mw × {0.10, 0.85} (typical baseline/operating ceiling).
 * Fallback when capacity is missing (e.g. CIM data): pick by station type — transformer
 * substations are typically 50 MW, regional/power 20 MW, others 10 MW.
 */
function guessMwForStation(station: NemoStation | undefined): { min: number; max: number } {
  const cap = station?.installed_capacity_mw ?? 0;
  if (cap > 0) {
    return { min: +(cap * 0.10).toFixed(1), max: +(cap * 0.85).toFixed(1) };
  }
  const type = (station?.type || "").toLowerCase();
  const fallbackMax =
    type.includes("transformer") || type === "t" ? 50.0 :
    type === "power" || type === "r" ? 20.0 :
    10.0;
  return { min: +(fallbackMax * 0.10).toFixed(1), max: fallbackMax };
}

const today = new Date();
const oneWeekAgo = new Date(today.getTime() - 7 * 86400_000);

function isoLocal(d: Date): string {
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

type GeneratorPanelProps = {
  profileRefreshTick?: number;
  selectedStations?: string[];
  stationsCache?: NemoStation[];
  onGoToStations?: () => void;
  onGoToJobs?: () => void;
  onClearStations?: () => void;
};

export default function GeneratorPanel({
  profileRefreshTick = 0,
  selectedStations = [],
  stationsCache = [],
  onGoToStations,
  onGoToJobs,
  onClearStations,
}: GeneratorPanelProps) {
  const [profiles, setProfiles] = useState<ProfileInfo[]>([]);
  const [regions, setRegions] = useState<RegionInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<GenerateSummary | null>(null);
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [source, setSource] = useState<"profile" | "region" | "stations">("profile");
  const [regionName, setRegionName] = useState<string>("");
  const [mix, setMix] = useState<MixState>({
    entries: [{ profile: "household", weight: 1.0 }],
    prosumer_share: 0.0,
    prosumer_kwh_per_day: 20.0,
  });
  const [mixDirty, setMixDirty] = useState(false);
  const [mpidPerStation, setMpidPerStation] = useState(100);
  const [stationConstraints, setStationConstraints] = useState<Record<string, StationConstraint>>({});
  const [bulkMin, setBulkMin] = useState<string>("");
  const [bulkMax, setBulkMax] = useState<string>("");
  const [bulkForceMax, setBulkForceMax] = useState(false);
  const [showPerStation, setShowPerStation] = useState(false);
  const [stationSearch, setStationSearch] = useState("");

  const [req, setReq] = useState<GenerateRequest>({
    locations: 5,
    start: isoLocal(oneWeekAgo),
    end: isoLocal(today),
    profile: "household",
    seed: 42,
    production_ratio: 0,
    outages: 2,
    outage_duration_minutes_mean: 30,
    overvoltage_events: 5,
    undervoltage_events: 5,
    voltage_nominal: 230,
    phase_imbalance_pct: 0.8,
    voltage_interval_minutes: 60,
    include_energy: true,
    include_voltage: false,
  });

  useEffect(() => {
    listProfiles().then(setProfiles).catch((e) => setError(String(e)));
    listRegions()
      .then((rs) => {
        setRegions(rs);
        if (rs.length && !regionName) {
          setRegionName(rs[0].name);
          setMix({
            entries: rs[0].entries.map((e) => ({ ...e })),
            prosumer_share: rs[0].prosumer_share,
            prosumer_kwh_per_day: rs[0].prosumer_kwh_per_day,
          });
        }
      })
      .catch((e) => setError(String(e)));
  }, [profileRefreshTick]);

  const update = <K extends keyof GenerateRequest>(k: K, v: GenerateRequest[K]) =>
    setReq((r) => ({ ...r, [k]: v }));

  function pickRegion(name: string) {
    setRegionName(name);
    const r = regions.find((x) => x.name === name);
    if (r) {
      setMix({
        entries: r.entries.map((e) => ({ ...e })),
        prosumer_share: r.prosumer_share,
        prosumer_kwh_per_day: r.prosumer_kwh_per_day,
      });
      setMixDirty(false);
    }
  }

  function onMixChange(next: MixState) {
    setMix(next);
    setMixDirty(true);
  }

  function buildRequest(): GenerateRequest {
    const baseEnergyFormat = { energy_format: energyFormat };
    if (source === "stations") {
      const constraints: Record<string, StationConstraint> = {};
      for (const sid of selectedStations) {
        const c = stationConstraints[sid];
        if (c && (c.min_mw != null || c.max_mw != null)) {
          constraints[sid] = c;
        }
      }
      const baseReq: GenerateRequest = {
        ...req,
        ...baseEnergyFormat,
        region: null,
        region_mix: mixDirty ? { ...mix } : null,
        station_ids: selectedStations,
        mpid_per_station: mpidPerStation,
        station_constraints: Object.keys(constraints).length ? constraints : null,
      };
      if (!mixDirty && regionName) {
        baseReq.region = regionName;
      }
      return baseReq;
    }
    if (source === "region") {
      if (mixDirty) {
        return { ...req, ...baseEnergyFormat, region: null, region_mix: { ...mix }, station_ids: null };
      }
      return { ...req, ...baseEnergyFormat, region: regionName, region_mix: null, station_ids: null };
    }
    return { ...req, ...baseEnergyFormat, region: null, region_mix: null, station_ids: null };
  }

  function autoFillConstraints() {
    const next: Record<string, StationConstraint> = {};
    for (const sid of selectedStations) {
      const station = stationsCache.find((s) => s.id === sid);
      const guess = guessMwForStation(station);
      next[sid] = { min_mw: guess.min, max_mw: guess.max };
    }
    setStationConstraints(next);
  }

  function setConstraint(sid: string, field: "min_mw" | "max_mw", value: string) {
    const num = value === "" ? null : Number(value);
    setStationConstraints((prev) => ({
      ...prev,
      [sid]: { ...prev[sid], [field]: num },
    }));
  }

  function setForceMax(sid: string, on: boolean) {
    setStationConstraints((prev) => ({
      ...prev,
      [sid]: { ...prev[sid], force_max: on },
    }));
  }

  function applyBulkToAll() {
    const min = bulkMin === "" ? null : Number(bulkMin);
    const max = bulkMax === "" ? null : Number(bulkMax);
    const next: Record<string, StationConstraint> = {};
    for (const sid of selectedStations) {
      next[sid] = { min_mw: min, max_mw: max, force_max: bulkForceMax };
    }
    setStationConstraints(next);
  }

  function clearAllConstraints() {
    setStationConstraints({});
  }

  function forceMaxAll() {
    const next: Record<string, StationConstraint> = { ...stationConstraints };
    for (const sid of selectedStations) {
      const station = stationsCache.find((s) => s.id === sid);
      const guess = guessMwForStation(station);
      next[sid] = {
        ...next[sid],
        max_mw: next[sid]?.max_mw ?? guess.max,
        force_max: true,
      };
    }
    setStationConstraints(next);
  }

  async function onRun() {
    setBusy(true);
    setError(null);
    try {
      const out = buildRequest();
      const [s, p] = await Promise.all([generateSummary(out), generatePreview(out)]);
      setSummary(s);
      setPreview(p);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  const [format, setFormat] = useState<DownloadFormat>("csv");
  const [energyFormat, setEnergyFormat] = useState<"long" | "elhub">("long");

  async function onDownload(kind: "energy" | "voltage" | "both") {
    setBusy(true);
    setError(null);
    try {
      await downloadKind(buildRequest(), kind, format);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  async function onStartJob() {
    setBusy(true);
    setError(null);
    try {
      await createJob(buildRequest());
      onGoToJobs?.();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid-2">
      <div className="panel">
        <h2>Parametre</h2>

        <label>
          Kilde
          <HelpIcon text="Profil = alle lokasjoner har samme profil. Region = en miks av flere profiler med vekter, og en valgfri andel som får solproduksjon lagt på." />
        </label>
        <div className="btn-row" style={{ marginTop: 0, marginBottom: 12 }}>
          <button
            type="button"
            className={source === "profile" ? "btn-primary" : "btn-secondary"}
            onClick={() => setSource("profile")}
          >
            Profil
          </button>
          <button
            type="button"
            className={source === "region" ? "btn-primary" : "btn-secondary"}
            onClick={() => setSource("region")}
          >
            Region
          </button>
          <button
            type="button"
            className={source === "stations" ? "btn-primary" : "btn-secondary"}
            onClick={() => setSource("stations")}
          >
            Stasjoner{selectedStations.length > 0 ? ` (${selectedStations.length})` : ""}
          </button>
        </div>

        {source === "profile" && (
          <>
            <label>
              Profil
              <HelpIcon text="Statistisk fingeravtrykk som beskriver døgn-/uke-/sesongprofil, spenningsnivå og hendelsesrate. Built-in profiler dekker norske nøkkelgrupper; trente profiler kommer fra opplastet CSV." />
            </label>
            <select value={req.profile} onChange={(e) => update("profile", e.target.value)}>
              {profiles.map((p) => (
                <option key={p.name} value={p.name}>
                  {p.name} ({p.source})
                </option>
              ))}
            </select>
          </>
        )}

        {source === "region" && (
          <>
            <label>
              Region
              <HelpIcon text="Velg en navngitt region som utgangspunkt. Miksen vises og kan redigeres under — endringer markerer den som tilpasset (sendes inline)." />
            </label>
            <select value={regionName} onChange={(e) => pickRegion(e.target.value)}>
              {regions.map((r) => (
                <option key={r.name} value={r.name}>
                  {r.name} ({r.source})
                </option>
              ))}
            </select>
            {mixDirty && (
              <div style={{ fontSize: 12, color: "var(--accent-2)", marginTop: -8, marginBottom: 8 }}>
                Tilpasset miks (sendes inline). Lagre i Regioner-fanen for å gjenbruke.
              </div>
            )}
            <RegionMixEditor state={mix} profiles={profiles} onChange={onMixChange} />
          </>
        )}

        {source === "stations" && (
          <>
            {selectedStations.length === 0 ? (
              <div style={{ background: "var(--panel-2)", padding: 16, borderRadius: 4, marginBottom: 12 }}>
                <p style={{ marginTop: 0, color: "var(--muted)", fontSize: 13 }}>
                  Ingen stasjoner valgt. Gå til Stasjoner-fanen for å laste opp NEMO og velge stasjoner på kartet.
                </p>
                <button type="button" className="btn-primary" onClick={onGoToStations}>
                  Gå til Stasjoner-fanen
                </button>
              </div>
            ) : (
              <>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 8 }}>
                  <span style={{ fontSize: 13 }}>
                    <strong>{selectedStations.length}</strong> stasjoner ×{" "}
                    <strong>{mpidPerStation}</strong> mpid ={" "}
                    <strong>{(selectedStations.length * mpidPerStation).toLocaleString()}</strong> målepunkter
                  </span>
                  <button type="button" className="btn-secondary" onClick={onClearStations} style={{ padding: "2px 8px", fontSize: 11 }}>
                    Tøm utvalg
                  </button>
                </div>

                <label>
                  Mpid per stasjon
                  <HelpIcon text="Antall syntetiske målepunkt som genereres for hver valgte stasjon. Profil tildeles per mpid iht. miksen under." />
                </label>
                <input
                  type="number"
                  min={1}
                  max={10000}
                  value={mpidPerStation}
                  onChange={(e) => setMpidPerStation(Number(e.target.value))}
                />

                <label>
                  Profil-miks per mpid
                  <HelpIcon text="Hver mpid trekkes fra denne miksen iht. vekt — samme logikk som Region-modus. Default = norge_2024." />
                </label>
                <RegionMixEditor state={mix} profiles={profiles} onChange={onMixChange} />

                <div style={{ marginTop: 12, marginBottom: 4 }}>
                  <label style={{ marginBottom: 4 }}>
                    MW-grenser per stasjon
                    <HelpIcon text="Min/max for netto last (A+ minus A-) per stasjon, aggregert per time. Anvendes etter generering. 'Force max' tvinger snitt opp mot 85% av taket og peaks treffer maks." />
                  </label>
                </div>

                <div style={{ background: "var(--panel-2)", padding: 10, borderRadius: 4, marginBottom: 8 }}>
                  <div style={{ fontSize: 11, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 6 }}>
                    Sett for alle {selectedStations.length} valgte
                  </div>
                  <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
                    <div style={{ flex: 1 }}>
                      <label style={{ marginBottom: 2, fontSize: 11 }}>Min MW</label>
                      <input
                        type="number"
                        step={0.1}
                        placeholder="—"
                        value={bulkMin}
                        onChange={(e) => setBulkMin(e.target.value)}
                        disabled={bulkForceMax}
                        style={{ marginBottom: 0, padding: "4px 6px", opacity: bulkForceMax ? 0.3 : 1 }}
                      />
                    </div>
                    <div style={{ flex: 1 }}>
                      <label style={{ marginBottom: 2, fontSize: 11 }}>Max MW</label>
                      <input
                        type="number"
                        step={0.1}
                        placeholder="—"
                        value={bulkMax}
                        onChange={(e) => setBulkMax(e.target.value)}
                        style={{ marginBottom: 0, padding: "4px 6px", borderColor: bulkForceMax ? "var(--accent-2)" : undefined }}
                      />
                    </div>
                    <label style={{ display: "flex", alignItems: "center", gap: 4, fontSize: 11, marginBottom: 4, cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={bulkForceMax}
                        onChange={(e) => setBulkForceMax(e.target.checked)}
                        style={{ width: "auto", marginBottom: 0 }}
                      />
                      Force max
                    </label>
                  </div>
                  <div className="btn-row" style={{ marginTop: 6 }}>
                    <button type="button" className="btn-primary" onClick={applyBulkToAll} style={{ padding: "4px 10px", fontSize: 12 }}>
                      Anvend på alle
                    </button>
                    <button type="button" className="btn-secondary" onClick={autoFillConstraints} style={{ padding: "4px 10px", fontSize: 12 }} title="Gjett basert på NEMO installert kapasitet (eller type-default for CIM uten kapasitet)">
                      Gjett per kapasitet
                    </button>
                    <button type="button" className="btn-secondary" onClick={clearAllConstraints} style={{ padding: "4px 10px", fontSize: 12 }}>
                      Nullstill
                    </button>
                  </div>
                </div>

                {(() => {
                  const overrideCount = Object.keys(stationConstraints).length;
                  return (
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => setShowPerStation(!showPerStation)}
                      style={{ padding: "4px 10px", fontSize: 11, marginBottom: 6 }}
                    >
                      {showPerStation ? "▼" : "▶"} Tilpass per stasjon ({overrideCount} satt)
                    </button>
                  );
                })()}

                {showPerStation && (
                  <div style={{ background: "var(--panel-2)", padding: 8, borderRadius: 4 }}>
                    <input
                      type="text"
                      placeholder={`Filtrer ${selectedStations.length} valgte stasjoner...`}
                      value={stationSearch}
                      onChange={(e) => setStationSearch(e.target.value)}
                      style={{ marginBottom: 6, padding: "4px 6px", fontSize: 12 }}
                    />
                    <div style={{ maxHeight: 320, overflowY: "auto" }}>
                      <table style={{ fontSize: 12 }}>
                        <thead>
                          <tr>
                            <th>Stasjon</th>
                            <th>Min MW</th>
                            <th>Max MW</th>
                            <th title="Tving data opp mot taket">FM</th>
                          </tr>
                        </thead>
                        <tbody>
                          {selectedStations
                            .map((sid) => ({ sid, st: stationsCache.find((x) => x.id === sid) }))
                            .filter(({ sid, st }) => {
                              if (!stationSearch) return true;
                              const q = stationSearch.toLowerCase();
                              return `${sid} ${st?.name ?? ""} ${st?.nuk ?? ""}`.toLowerCase().includes(q);
                            })
                            .slice(0, 200)
                            .map(({ sid, st }) => {
                              const c = stationConstraints[sid] ?? {};
                              const forced = !!c.force_max;
                              return (
                                <tr key={sid}>
                                  <td>
                                    <div style={{ fontWeight: 500 }}>{st?.name ?? sid}</div>
                                    <div style={{ color: "var(--muted)", fontSize: 10 }}>
                                      {st?.zone ?? ""} · {st?.nuk ?? ""}
                                    </div>
                                  </td>
                                  <td>
                                    <input
                                      type="number" step={0.1}
                                      value={forced ? "" : (c.min_mw ?? "")}
                                      onChange={(e) => setConstraint(sid, "min_mw", e.target.value)}
                                      placeholder="—"
                                      disabled={forced}
                                      style={{ marginBottom: 0, padding: "2px 4px", opacity: forced ? 0.3 : 1, width: 70 }}
                                    />
                                  </td>
                                  <td>
                                    <input
                                      type="number" step={0.1}
                                      value={c.max_mw ?? ""}
                                      onChange={(e) => setConstraint(sid, "max_mw", e.target.value)}
                                      placeholder="—"
                                      style={{
                                        marginBottom: 0, padding: "2px 4px", width: 70,
                                        borderColor: forced ? "var(--accent-2)" : undefined,
                                      }}
                                    />
                                  </td>
                                  <td style={{ textAlign: "center" }}>
                                    <input
                                      type="checkbox"
                                      checked={forced}
                                      onChange={(e) => setForceMax(sid, e.target.checked)}
                                      style={{ width: "auto", marginBottom: 0 }}
                                    />
                                  </td>
                                </tr>
                              );
                            })}
                        </tbody>
                      </table>
                      {selectedStations.length > 200 && (
                        <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 6, textAlign: "center" }}>
                          Viser første 200 av {selectedStations.length}. Bruk søk for å finne spesifikke stasjoner.
                        </div>
                      )}
                    </div>
                  </div>
                )}
              </>
            )}
          </>
        )}

        <div className="row">
          {source !== "stations" && (
            <div>
              <label>
                Lokasjoner
                <HelpIcon text="Antall unike LOCATIONID som genereres. Hver lokasjon får uavhengig støy og hendelsesplan, men deler profilens grunnform." />
              </label>
              <input
                type="number"
                min={1}
                max={1000}
                value={req.locations}
                onChange={(e) => update("locations", Number(e.target.value))}
              />
            </div>
          )}
          <div>
            <label>
              Seed
              <HelpIcon text="Tilfeldighetsfrø — samme seed gir samme datasett hver gang. La stå tomt for nytt datasett ved hver kjøring." />
            </label>
            <input
              type="number"
              value={req.seed ?? ""}
              onChange={(e) => update("seed", e.target.value === "" ? null : Number(e.target.value))}
            />
          </div>
        </div>

        <div className="row">
          <div>
            <label>
              Start
              <HelpIcon text="Første tidspunkt i datasettet. Energi har timeoppløsning, spenning kan være 10/15/60 min." />
            </label>
            <input type="datetime-local" value={req.start} onChange={(e) => update("start", e.target.value)} />
          </div>
          <div>
            <label>
              Slutt
              <HelpIcon text="Eksklusiv slutt — siste rad er én oppløsning før dette tidspunktet." />
            </label>
            <input type="datetime-local" value={req.end} onChange={(e) => update("end", e.target.value)} />
          </div>
        </div>

        {source !== "stations" && (
          <>
            <label>
              Produksjon vs konsum (ratio)
              <HelpIcon text="0 = ren forbruker (ingen A-/R-), 1 = årsproduksjon = årsforbruk (typisk plusshus), >1 = nettoprodusent. Solprofil styrer hvordan produksjonen fordeles over døgnet og året." />
            </label>
            <input
              type="number"
              step={0.05}
              min={0}
              max={2}
              value={req.production_ratio ?? 0}
              onChange={(e) => update("production_ratio", Number(e.target.value))}
            />
          </>
        )}

        <div className="row">
          <div>
            <label>
              Utfall
              <HelpIcon text="Forventet antall strømbrudd per lokasjon over hele den valgte perioden (Poisson-fordelt rundt dette tallet). Eksempel: 5 her med 1-års periode tilsvarer ~5 utfall det året; med 1-måneds periode tilsvarer 5 utfall den måneden." />
            </label>
            <input
              type="number"
              step={1}
              value={req.outages ?? 0}
              onChange={(e) => update("outages", Number(e.target.value))}
            />
          </div>
          <div>
            <label>
              Utfall snittlengde (min)
              <HelpIcon text="Gjennomsnittlig varighet per utfall (eksponentialfordelt). Under utfall settes alle faser til 0V og VOLUME til 0." />
            </label>
            <input
              type="number"
              step={1}
              value={req.outage_duration_minutes_mean ?? 0}
              onChange={(e) => update("outage_duration_minutes_mean", Number(e.target.value))}
            />
          </div>
        </div>

        <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer", marginTop: 4 }}>
          <input
            type="checkbox"
            checked={req.include_voltage ?? false}
            onChange={(e) => update("include_voltage", e.target.checked)}
            style={{ width: "auto", marginBottom: 0 }}
          />
          <span>
            Generer spenningsdata (L1/L2/L3)
            <HelpIcon text="Spenningsdata dobler omtrent output-størrelsen og bremser generering. Skru på når du faktisk trenger FOL-grunnlag — energimålingene alene er nok for forbruksprognoser og effektberegning." />
          </span>
        </label>

        {req.include_voltage && (
          <>
            <div className="row">
              <div>
                <label>
                  Overspenning
                  <HelpIcon text="Forventet antall overspenningshendelser per lokasjon over hele den valgte perioden (FOL: spenning > 253V = +10% over nominell). Synes som L_MAX-spisser." />
                </label>
                <input
                  type="number"
                  step={1}
                  value={req.overvoltage_events ?? 0}
                  onChange={(e) => update("overvoltage_events", Number(e.target.value))}
                />
              </div>
              <div>
                <label>
                  Underspenning
                  <HelpIcon text="Forventet antall underspenningshendelser per lokasjon over hele den valgte perioden (FOL: spenning < 207V = -10% under nominell). Synes som L_MIN-dipp." />
                </label>
                <input
                  type="number"
                  step={1}
                  value={req.undervoltage_events ?? 0}
                  onChange={(e) => update("undervoltage_events", Number(e.target.value))}
                />
              </div>
            </div>

            <div className="row">
              <div>
                <label>
                  Nominell spenning (V)
                  <HelpIcon text="Referansespenning fase-jord. Norge: 230V. Generatoren trekker last-fall (volt per kW) fra denne baselinjen." />
                </label>
                <input
                  type="number"
                  value={req.voltage_nominal ?? 230}
                  onChange={(e) => update("voltage_nominal", Number(e.target.value))}
                />
              </div>
              <div>
                <label>
                  Usymmetri (%)
                  <HelpIcon text="Standardavvik for spredning mellom de tre fasenes AVG-verdi, i prosent av nominell spenning. FOL-grensen er 2%. Sett til 0 for perfekt balanserte faser." />
                </label>
                <input
                  type="number"
                  step={0.1}
                  value={req.phase_imbalance_pct ?? 0.8}
                  onChange={(e) => update("phase_imbalance_pct", Number(e.target.value))}
                />
              </div>
            </div>

            <label>
              Spenningsoppløsning (min)
              <HelpIcon text="Tidsoppløsning på spenningsmålingene. Energi-rader er alltid 60 min. 10/15 min gir flere spenningsrader per energirad (lasten broadcaster ned)." />
            </label>
            <select
              value={req.voltage_interval_minutes ?? 60}
              onChange={(e) => update("voltage_interval_minutes", Number(e.target.value))}
            >
              <option value={10}>10 min</option>
              <option value={15}>15 min</option>
              <option value={60}>1 time</option>
            </select>
          </>
        )}

        <div className="btn-row">
          <button className="btn-primary" onClick={onRun} disabled={busy}>
            {busy ? "Kjører..." : "Generér forhåndsvisning"}
          </button>
          <button className="btn-secondary" onClick={onStartJob} disabled={busy} title="Kjør i bakgrunn, skriver Parquet-shards direkte til /data/jobs/">
            Start bakgrunnsjob
          </button>
        </div>

        <div className="row">
          <div>
            <label>
              Format
              <HelpIcon text="CSV: standard utleveringsformat. JSON: bra for programmatisk bruk. Parquet: kompakt kolonnelagring, raskest å lese inn i pandas/Spark for store datasett." />
            </label>
            <select value={format} onChange={(e) => setFormat(e.target.value as DownloadFormat)}>
              <option value="csv">CSV</option>
              <option value="json">JSON</option>
              <option value="parquet">Parquet</option>
            </select>
          </div>
          <div>
            <label>
              Energi-schema
              <HelpIcon text="'Lang': LOCATIONID/TIME/SERIE/READING/VOLUME (kanonisk, 4 serier som rader). 'ElHub AMS': wide-format med mpid/timestamp(UTC)/forbruk_kwh/reaktivt_kvarh/kvalitet/kilde/mrid_stasjon — matcher case-skjemaet." />
            </label>
            <select value={energyFormat} onChange={(e) => setEnergyFormat(e.target.value as "long" | "elhub")}>
              <option value="long">Lang (SERIE-rader)</option>
              <option value="elhub">ElHub AMS</option>
            </select>
          </div>
        </div>

        <div className="btn-row">
          <button className="btn-secondary" onClick={() => onDownload("energy")} disabled={busy}>
            Last ned energi
          </button>
          <button
            className="btn-secondary"
            onClick={() => onDownload("voltage")}
            disabled={busy || !req.include_voltage}
            title={!req.include_voltage ? "Aktiver 'Generer spenningsdata' for å laste ned spenning" : undefined}
          >
            Last ned spenning
          </button>
          <button
            className="btn-secondary"
            onClick={() => onDownload("both")}
            disabled={busy || !req.include_voltage}
            title={!req.include_voltage ? "Trenger spenning aktivert for begge" : undefined}
          >
            Last ned begge {format === "json" ? "(JSON)" : "(ZIP)"}
          </button>
        </div>

        {error && <div className="error">{error}</div>}
      </div>

      <div>
        <div className="panel">
          <h2>Resultat</h2>
          {summary ? (
            <>
              <div className="summary">
                <div className="metric">
                  <div className="label">
                    Energi-rader
                    <HelpIcon text="Totalt antall rader i energi-datasettet (lokasjoner × timer × aktive serier A+/A-/R+/R-)." />
                  </div>
                  <div className="value">{summary.energy_rows.toLocaleString()}</div>
                </div>
                {summary.voltage_rows > 0 && (
                  <div className="metric">
                    <div className="label">
                      Spenning-rader
                      <HelpIcon text="Totalt antall rader i spenningsdatasettet (lokasjoner × intervaller iht. valgt oppløsning)." />
                    </div>
                    <div className="value">{summary.voltage_rows.toLocaleString()}</div>
                  </div>
                )}
                <div className="metric">
                  <div className="label">
                    Total kWh
                    <HelpIcon text="Summert VOLUME for A+ (forbruk inn) over alle lokasjoner og hele tidsrommet." />
                  </div>
                  <div className="value">{summary.summary.energy_volume_total.toFixed(0)}</div>
                </div>
                {summary.voltage_rows > 0 && (
                  <>
                    <div className="metric">
                      <div className="label">
                        Snitt L1_AVG
                        <HelpIcon text="Gjennomsnittlig L1-spenning over alle rader. Lavere enn nominell pga. last-fall (spenning faller når lasten øker)." />
                      </div>
                      <div className="value">{summary.summary.voltage_mean_l1_avg.toFixed(1)} V</div>
                    </div>
                    <div className="metric">
                      <div className="label">
                        Utfallstimer
                        <HelpIcon text="Antall timer hvor L1_AVG var under 10V — altså strømbrudd. Stemmer omtrent med (utfall/år × år × utfall_lengde / 60)." />
                      </div>
                      <div className="value">{summary.summary.outage_hours_seen}</div>
                    </div>
                    <div className="metric">
                      <div className="label">
                        Snitt usymmetri
                        <HelpIcon text="Gjennomsnittlig usymmetri-% over alle spenningsmålinger. FOL-grense er 2%; bør holde seg klart under." />
                      </div>
                      <div className="value">{summary.summary.mean_symmetry_pct.toFixed(2)} %</div>
                    </div>
                  </>
                )}
              </div>
            </>
          ) : (
            <p style={{ color: "var(--muted)" }}>Trykk "Generér forhåndsvisning" for å se data.</p>
          )}
        </div>

        {preview && preview.preview_location && (
          <>
            <div className="panel" style={{ marginTop: 16 }}>
              <h2>
                Energi — {preview.preview_location}
                {preview.bucket_minutes && preview.bucket_minutes > 60 && (
                  <span style={{ color: "var(--muted)", fontSize: 11, marginLeft: 8, textTransform: "none", letterSpacing: 0 }}>
                    aggregert til {preview.bucket_minutes} min/bucket
                  </span>
                )}
              </h2>
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={preview.energy_points}>
                  <CartesianGrid stroke="#2a3441" strokeDasharray="3 3" />
                  <XAxis dataKey="time" stroke="#8390a0" hide />
                  <YAxis stroke="#8390a0" />
                  <Tooltip contentStyle={{ background: "#1d2530", border: "1px solid #2a3441" }} />
                  <Legend verticalAlign="top" height={28} />
                  <Line type="monotone" dataKey="a_plus" name="A+ (kWh)" stroke="#5fd2c7" dot={false} />
                  <Line type="monotone" dataKey="a_minus" name="A- (kWh)" stroke="#f0a155" dot={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>

            {preview.voltage_points.length > 0 && (
              <>
                <div className="panel" style={{ marginTop: 16 }}>
                  <h2>Spenning — {preview.preview_location}</h2>
                  <ResponsiveContainer width="100%" height={240}>
                    <LineChart data={preview.voltage_points}>
                      <CartesianGrid stroke="#2a3441" strokeDasharray="3 3" />
                      <XAxis dataKey="time" stroke="#8390a0" hide />
                      <YAxis stroke="#8390a0" domain={[180, 260]} />
                      <Tooltip contentStyle={{ background: "#1d2530", border: "1px solid #2a3441" }} />
                      <Legend verticalAlign="top" height={28} />
                      <Line type="monotone" dataKey="l1_avg" name="L1" stroke="#5fd2c7" dot={false} />
                      <Line type="monotone" dataKey="l2_avg" name="L2" stroke="#f0a155" dot={false} />
                      <Line type="monotone" dataKey="l3_avg" name="L3" stroke="#a896f0" dot={false} />
                      <Line type="monotone" dataKey="l1_min" name="L1 min" stroke="#ef6360" dot={false} strokeDasharray="2 2" />
                      <Line type="monotone" dataKey="l1_max" name="L1 max" stroke="#ef6360" dot={false} strokeDasharray="2 2" />
                    </LineChart>
                  </ResponsiveContainer>
                </div>

                <div className="panel" style={{ marginTop: 16 }}>
                  <h2>Usymmetri</h2>
                  <ResponsiveContainer width="100%" height={160}>
                    <LineChart data={preview.voltage_points}>
                      <CartesianGrid stroke="#2a3441" strokeDasharray="3 3" />
                      <XAxis dataKey="time" stroke="#8390a0" hide />
                      <YAxis stroke="#8390a0" />
                      <Tooltip contentStyle={{ background: "#1d2530", border: "1px solid #2a3441" }} />
                      <Line type="monotone" dataKey="symmetry" name="SYMMETRY (%)" stroke="#ef6360" dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}
