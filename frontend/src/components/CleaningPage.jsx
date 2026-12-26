import React, { useState } from "react";
import { Check, Eye, Sparkles } from "lucide-react";
import { api } from "../api";

export default function CleaningPage({ datasetRecord, onApplied }) {
  const [type, setType] = useState("drop_duplicates");
  const [column, setColumn] = useState("");
  const [strategy, setStrategy] = useState("median");
  const [conversionType, setConversionType] = useState("number");
  const [value, setValue] = useState("");
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const columns = datasetRecord?.metadata?.columns_summary || [];
  const selectedColumn = columns.find(item => item.name === column);

  const operation = () => {
    if (type === "drop_duplicates" || type === "drop_missing") return { type };
    if (type === "fill_missing") return { type, column, strategy, ...(strategy === "constant" ? { value } : {}) };
    if (type === "clip_outliers") return { type, column };
    if (type === "convert_type") return { type, column, to: conversionType };
    if (type === "drop_columns") return { type, columns: [column] };
    return null;
  };

  const run = async (apply = false) => {
    if (!datasetRecord?.id) return;
    setBusy(true);
    setError("");
    try {
      const result = apply
        ? await api.applyCleaning(datasetRecord.id, [operation()])
        : await api.previewCleaning(datasetRecord.id, [operation()]);
      setPreview(result);
      if (apply) onApplied?.(result);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  };

  if (!datasetRecord) {
    return <div className="glass-card" style={{ maxWidth: 820, margin: "50px auto", padding: 32 }}>Upload a dataset first to preview and apply reproducible cleaning steps.</div>;
  }

  const fieldNeeded = !["drop_duplicates", "drop_missing"].includes(type);
  return (
    <section className="animate-fade-in" style={{ maxWidth: 1100, margin: "0 auto", padding: "32px 24px 60px" }}>
      <header style={{ marginBottom: 24 }}>
        <span className="badge badge-purple">Dataset version {datasetRecord.version || 1}</span>
        <h1 style={{ fontSize: 28, fontWeight: 800, marginTop: 12 }}>Data cleaning</h1>
        <p style={{ color: "var(--text-muted)", marginTop: 6 }}>Preview each transformation first. Applying creates a new version and preserves the original.</p>
      </header>
      <div className="glass-card" style={{ padding: 24, display: "grid", gap: 18 }}>
        <label style={{ display: "grid", gap: 8, color: "var(--text-muted)" }}>
          Transformation
          <select className="input-field" value={type} onChange={event => { setType(event.target.value); setPreview(null); }}>
            <option value="drop_duplicates">Remove duplicate rows</option>
            <option value="fill_missing">Fill missing values</option>
            <option value="drop_missing">Remove rows with missing values</option>
            <option value="convert_type">Convert column type</option>
            <option value="clip_outliers">Clip numeric outliers (IQR)</option>
            <option value="drop_columns">Remove a column</option>
          </select>
        </label>
        {fieldNeeded && <label style={{ display: "grid", gap: 8, color: "var(--text-muted)" }}>
          Column
          <select className="input-field" value={column} onChange={event => { setColumn(event.target.value); setPreview(null); }}>
            <option value="">Select a column</option>
            {columns.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}
          </select>
        </label>}
        {type === "fill_missing" && <label style={{ display: "grid", gap: 8, color: "var(--text-muted)" }}>
          Fill strategy
          <select className="input-field" value={strategy} onChange={event => { setStrategy(event.target.value); setPreview(null); }}>
            {selectedColumn?.is_numeric && <><option value="median">Median</option><option value="mean">Mean</option></>}
            <option value="mode">Most frequent value</option><option value="constant">Constant value</option><option value="drop_rows">Drop rows missing this value</option>
          </select>
        </label>}
        {type === "fill_missing" && strategy === "constant" && <input className="input-field" value={value} onChange={event => { setValue(event.target.value); setPreview(null); }} placeholder="Replacement value" />}
        {type === "convert_type" && <label style={{ display: "grid", gap: 8, color: "var(--text-muted)" }}>
          Convert to
          <select className="input-field" value={conversionType} onChange={event => { setConversionType(event.target.value); setPreview(null); }}>
            <option value="number">Number</option><option value="string">String</option><option value="category">Category</option><option value="datetime">Date/time</option>
          </select>
        </label>}
        {error && <div role="alert" style={{ color: "#fb7185" }}>{error}</div>}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
          <button className="btn btn-secondary" onClick={() => run(false)} disabled={busy || (fieldNeeded && !column)}><Eye size={16} /> {busy ? "Working…" : "Preview changes"}</button>
          <button className="btn btn-primary" onClick={() => run(true)} disabled={busy || !preview || Boolean(preview.version) || (fieldNeeded && !column)}><Check size={16} /> Apply as new version</button>
        </div>
      </div>
      {preview && <div className="glass-card" style={{ padding: 24, marginTop: 20 }}>
        <h2 style={{ fontSize: 18, display: "flex", alignItems: "center", gap: 8 }}><Sparkles size={18} /> Before / after</h2>
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap", margin: "16px 0" }}>
          <span>Rows: {preview.before.rows} → {preview.after.rows}</span><span>Columns: {preview.before.columns} → {preview.after.columns}</span><span>Missing cells: {preview.before.missing_cells} → {preview.after.missing_cells}</span>
        </div>
        {preview.version && <p role="status">Saved dataset version {preview.version}.</p>}
        <div className="custom-table-container"><table className="custom-table"><thead><tr>{Object.keys(preview.preview[0] || {}).map(name => <th key={name}>{name}</th>)}</tr></thead><tbody>{preview.preview.map((row, index) => <tr key={index}>{Object.values(row).map((cell, cellIndex) => <td key={cellIndex}>{cell == null ? "—" : String(cell)}</td>)}</tr>)}</tbody></table></div>
      </div>}
    </section>
  );
}
