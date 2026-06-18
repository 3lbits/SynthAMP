import { useEffect, useMemo, useState } from "react";
import { CircleMarker, MapContainer, Popup, TileLayer, useMap } from "react-leaflet";
import "leaflet/dist/leaflet.css";
import {
  NemoStation,
  NemoStatus,
  nemoClear,
  nemoImport,
  nemoStations,
  nemoStatus,
} from "../api";
import HelpIcon from "./HelpIcon";

function FitBounds({ stations }: { stations: NemoStation[] }) {
  const map = useMap();
  useEffect(() => {
    const coords = stations
      .filter((s) => s.lat != null && s.lon != null)
      .map((s) => [s.lat as number, s.lon as number]) as [number, number][];
    if (coords.length > 0) {
      map.fitBounds(coords as any, { padding: [40, 40], maxZoom: 12 });
    }
  }, [stations.length]);
  return null;
}

export default function StationsPanel({
  selectedIds,
  onSelectionChange,
  onStationsLoaded,
  active = true,
}: {
  selectedIds: string[];
  onSelectionChange: (ids: string[]) => void;
  onStationsLoaded?: (stations: NemoStation[]) => void;
  active?: boolean;
}) {
  const [status, setStatus] = useState<NemoStatus | null>(null);
  const [stations, setStations] = useState<NemoStation[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState<"all" | "T" | "R">("all");
  const [nukFilter, setNukFilter] = useState<string>("all");
  const [zoneFilter, setZoneFilter] = useState<string>("all");

  const ZONE_COLORS: Record<string, string> = {
    NO1: "#5fd2c7", NO2: "#f0a155", NO3: "#a896f0", NO4: "#7fb3ef", NO5: "#ef6360",
  };

  async function refresh() {
    try {
      const s = await nemoStatus();
      setStatus(s);
      if (s.loaded) {
        const fetched = await nemoStations();
        setStations(fetched);
        onStationsLoaded?.(fetched);
      } else {
        setStations([]);
        onStationsLoaded?.([]);
      }
    } catch (e) {
      setError(String(e));
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function onImport(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      await nemoImport(file);
      await refresh();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function onClear() {
    if (!confirm("Slette importert NEMO-modell?")) return;
    setBusy(true);
    try {
      await nemoClear();
      onSelectionChange([]);
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  const filtered = useMemo(() => {
    const f = filter.toLowerCase();
    return stations.filter((s) => {
      if (typeFilter !== "all" && s.type !== typeFilter) return false;
      if (nukFilter !== "all" && s.nuk !== nukFilter) return false;
      if (zoneFilter !== "all" && (s.zone || "Ukjent") !== zoneFilter) return false;
      if (f && !`${s.id} ${s.name}`.toLowerCase().includes(f)) return false;
      return true;
    });
  }, [stations, filter, typeFilter, nukFilter, zoneFilter]);

  function selectZone(zoneId: string) {
    const ids = new Set(selectedIds);
    stations.forEach((s) => {
      if ((s.zone || "Ukjent") === zoneId) ids.add(s.id);
    });
    onSelectionChange([...ids]);
  }

  function toggle(id: string) {
    onSelectionChange(
      selectedIds.includes(id)
        ? selectedIds.filter((x) => x !== id)
        : [...selectedIds, id]
    );
  }

  function selectAllFiltered() {
    const ids = new Set(selectedIds);
    filtered.forEach((s) => ids.add(s.id));
    onSelectionChange([...ids]);
  }
  function clearSelection() {
    onSelectionChange([]);
  }

  const stationsWithCoords = stations.filter((s) => s.lat != null && s.lon != null);
  const totalCapacity = filtered
    .filter((s) => selectedIds.includes(s.id))
    .reduce((sum, s) => sum + s.installed_capacity_mw, 0);

  return (
    <div>
      <div className="panel" style={{ marginBottom: 16 }}>
        <h2>NEMO-modell</h2>
        <p style={{ color: "var(--muted)", fontSize: 13 }}>
          Last opp NEMO som Turtle/RDF. Stasjoner og målepunkt-mappinger parses og lagres lokalt — kan brukes
          som grunnlag for å generere AMS-data koblet til stasjoner.
        </p>

        {status?.loaded ? (
          <div style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
            <div className="metric" style={{ flex: 1, minWidth: 130 }}>
              <div className="label">Fil</div>
              <div className="value" style={{ fontSize: 14 }}>{status.source_filename}</div>
            </div>
            <div className="metric" style={{ flex: 1, minWidth: 120 }}>
              <div className="label">Stasjoner</div>
              <div className="value">{status.station_count}</div>
            </div>
            <div className="metric" style={{ flex: 1, minWidth: 120 }}>
              <div className="label">Mpid-mappinger</div>
              <div className="value">{status.mpid_count}</div>
            </div>
            <div className="metric" style={{ flex: 1, minWidth: 120 }}>
              <div className="label">Kart-koordinater</div>
              <div className="value">{status.has_coordinates ? "ja" : "nei"}</div>
            </div>
            <button className="btn-secondary" onClick={onClear} disabled={busy}>Slett NEMO</button>
          </div>
        ) : (
          <div>
            <label>NEMO-fil (Turtle, N-triples, eller JSON-LD)</label>
            <input type="file" accept=".ttl,.nt,.jsonld,.json,.rdf,.xml" onChange={onImport} disabled={busy} />
          </div>
        )}
        {error && <div className="error">{error}</div>}
      </div>

      {status?.loaded && stations.length > 0 && (
        <div className="grid-2">
          <div className="panel">
            <h2>
              Stasjoner
              <HelpIcon text="Klikk for å velge stasjoner. Valg overføres til Generér-fanen som basis for syntetisk datagenerering." />
            </h2>

            <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
              <input
                placeholder="Søk navn eller ID..."
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                style={{ marginBottom: 0, flex: "2 1 200px" }}
              />
              <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value as any)} style={{ marginBottom: 0, flex: "1 1 100px" }}>
                <option value="all">Alle typer</option>
                <option value="T">Bare T</option>
                <option value="R">Bare R</option>
              </select>
              <select value={zoneFilter} onChange={(e) => setZoneFilter(e.target.value)} style={{ marginBottom: 0, flex: "1 1 100px" }}>
                <option value="all">Alle soner</option>
                {Object.entries(status.zones).map(([z, n]) => (
                  <option key={z} value={z}>{z} ({n})</option>
                ))}
              </select>
              {status.nuks.length > 1 && (
                <select value={nukFilter} onChange={(e) => setNukFilter(e.target.value)} style={{ marginBottom: 0, flex: "1 1 120px" }}>
                  <option value="all">Alle fylker</option>
                  {status.nuks.map((n) => <option key={n} value={n}>{n}</option>)}
                </select>
              )}
            </div>

            <div style={{ display: "flex", gap: 6, marginBottom: 8, flexWrap: "wrap", alignItems: "center" }}>
              <span style={{ fontSize: 11, color: "var(--muted)", textTransform: "uppercase", letterSpacing: "0.05em" }}>Velg alle i sone:</span>
              {["NO1", "NO2", "NO3", "NO4", "NO5"].map((z) => {
                const count = status.zones[z] ?? 0;
                if (count === 0) return null;
                return (
                  <button
                    key={z}
                    type="button"
                    className="btn-secondary"
                    onClick={() => selectZone(z)}
                    style={{ padding: "4px 10px", fontSize: 11, borderColor: ZONE_COLORS[z], color: ZONE_COLORS[z] }}
                    title={`${count} stasjoner`}
                  >
                    {z} ({count})
                  </button>
                );
              })}
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "var(--muted)", marginBottom: 4 }}>
              <span>
                {selectedIds.length} av {stations.length} valgt — total kapasitet {totalCapacity.toFixed(1)} MW
              </span>
              <span>
                <button className="btn-secondary" style={{ padding: "2px 8px", fontSize: 11 }} onClick={selectAllFiltered}>
                  Velg alle synlige
                </button>{" "}
                <button className="btn-secondary" style={{ padding: "2px 8px", fontSize: 11 }} onClick={clearSelection}>
                  Tøm
                </button>
              </span>
            </div>

            <div style={{ maxHeight: 480, overflowY: "auto" }}>
              <table>
                <thead>
                  <tr>
                    <th></th>
                    <th>ID</th>
                    <th>Navn</th>
                    <th>Sone</th>
                    <th>Type</th>
                    <th>Mpid</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((s) => (
                    <tr key={s.id} style={{ background: selectedIds.includes(s.id) ? "rgba(95, 210, 199, 0.08)" : undefined }}>
                      <td>
                        <input
                          type="checkbox"
                          checked={selectedIds.includes(s.id)}
                          onChange={() => toggle(s.id)}
                          style={{ width: "auto", marginBottom: 0 }}
                        />
                      </td>
                      <td><code style={{ fontSize: 11 }}>{s.id.slice(0, 8)}</code></td>
                      <td>{s.name}</td>
                      <td style={{ color: s.zone ? ZONE_COLORS[s.zone] : "var(--muted)", fontWeight: 600 }}>{s.zone ?? "—"}</td>
                      <td>{s.type}</td>
                      <td>{s.mpid_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
            <div style={{ padding: "12px 16px", borderBottom: "1px solid var(--border)" }}>
              <h2 style={{ margin: 0 }}>
                Kart
                {!status.has_coordinates && (
                  <span style={{ color: "var(--muted)", fontSize: 12, marginLeft: 12, textTransform: "none", letterSpacing: 0 }}>
                    (ingen lat/lon i NEMO — bruker tabellen til venstre)
                  </span>
                )}
              </h2>
            </div>
            <div style={{ height: 540 }}>
              {stationsWithCoords.length > 0 && active ? (
                <MapContainer
                  center={[60.5, 10.5]}
                  zoom={6}
                  style={{ height: "100%", width: "100%" }}
                >
                  <TileLayer
                    attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
                    url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                  />
                  <FitBounds stations={stationsWithCoords} />
                  {stationsWithCoords.map((s) => {
                    const selected = selectedIds.includes(s.id);
                    const zoneColor = s.zone ? ZONE_COLORS[s.zone] : "#8390a0";
                    const radius = selected ? 8 : 5;
                    return (
                      <CircleMarker
                        key={s.id}
                        center={[s.lat as number, s.lon as number]}
                        radius={radius}
                        pathOptions={{
                          color: selected ? "#ffffff" : zoneColor,
                          weight: selected ? 2 : 1,
                          fillColor: zoneColor,
                          fillOpacity: selected ? 0.9 : 0.55,
                        }}
                        eventHandlers={{ click: () => toggle(s.id) }}
                      >
                        <Popup>
                          <strong>{s.name}</strong> ({s.zone ?? "—"})<br />
                          {s.type}-stasjon · {s.nuk}<br />
                          {s.mpid_count} mpid<br />
                          <button onClick={() => toggle(s.id)}>
                            {selected ? "Fjern fra valg" : "Legg til i valg"}
                          </button>
                        </Popup>
                      </CircleMarker>
                    );
                  })}
                </MapContainer>
              ) : !active ? (
                <div style={{ padding: 20, color: "var(--muted)" }}>Kart lastes ved aktiv fane…</div>
              ) : (
                <div style={{ padding: 20, color: "var(--muted)" }}>Ingen koordinater å vise.</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
