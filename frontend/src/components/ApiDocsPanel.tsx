import { useState } from "react";

type DocFlavor = "swagger" | "redoc";

export default function ApiDocsPanel() {
  const [flavor, setFlavor] = useState<DocFlavor>("swagger");
  const path = flavor === "swagger" ? "/docs" : "/redoc";

  return (
    <div className="panel" style={{ padding: 0, overflow: "hidden" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, padding: "12px 16px", borderBottom: "1px solid var(--border)" }}>
        <h2 style={{ margin: 0 }}>API</h2>
        <div className="btn-row" style={{ marginTop: 0 }}>
          <button
            className={flavor === "swagger" ? "btn-primary" : "btn-secondary"}
            onClick={() => setFlavor("swagger")}
          >
            Swagger UI
          </button>
          <button
            className={flavor === "redoc" ? "btn-primary" : "btn-secondary"}
            onClick={() => setFlavor("redoc")}
          >
            ReDoc
          </button>
        </div>
        <span style={{ marginLeft: "auto", color: "var(--muted)", fontSize: 13 }}>
          <a href={path} target="_blank" rel="noreferrer">Åpne i ny fane</a>
          <span style={{ margin: "0 8px" }}>·</span>
          <a href="/openapi.json" target="_blank" rel="noreferrer">openapi.json</a>
        </span>
      </div>
      <iframe
        key={flavor}
        title="API-dokumentasjon"
        src={path}
        style={{ width: "100%", height: "calc(100vh - 200px)", border: "none", background: "white" }}
      />
    </div>
  );
}
