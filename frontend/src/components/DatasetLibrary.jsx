import React, { useCallback, useEffect, useState } from "react";
import { Database, Download, Trash2 } from "lucide-react";
import { api } from "../api";

export default function DatasetLibrary({ onOpen }) {
  const [datasets, setDatasets] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setError("");
    try {
      setDatasets(await api.listDatasets());
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  const openDataset = async (dataset) => {
    try {
      const file = await api.downloadDataset(dataset.id, dataset.dataset_name);
      onOpen({ record: dataset, file });
    } catch (requestError) {
      setError(requestError.message);
    }
  };

  const remove = async (dataset) => {
    if (!window.confirm(`Delete “${dataset.dataset_name}” and its saved versions?`)) return;
    try {
      await api.deleteDataset(dataset.id);
      setDatasets(current => current.filter(item => item.id !== dataset.id));
    } catch (requestError) {
      setError(requestError.message);
    }
  };

  return <section className="animate-fade-in" style={{ maxWidth: 1100, margin: "0 auto", padding: "32px 24px 60px" }}>
    <header style={{ marginBottom: 24 }}><span className="badge badge-cyan">Your workspace</span><h1 style={{ fontSize: 28, fontWeight: 800, marginTop: 12 }}>Datasets</h1><p style={{ color: "var(--text-muted)", marginTop: 6 }}>Private files and versions stored for your account.</p></header>
    {error && <p role="alert" style={{ color: "#fb7185", marginBottom: 16 }}>{error}</p>}
    {loading ? <div className="glass-card" style={{ padding: 24 }}>Loading datasets…</div> : datasets.length === 0 ? <div className="glass-card" style={{ padding: 32, textAlign: "center" }}><Database size={30} style={{ margin: "0 auto 12px" }} /><h2>No datasets yet</h2><p style={{ color: "var(--text-muted)", marginTop: 8 }}>Upload a CSV or Excel file to start an analysis.</p></div> : <div style={{ display: "grid", gap: 12 }}>
      {datasets.map(dataset => <article key={dataset.id} className="glass-card" style={{ padding: 20, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16, flexWrap: "wrap" }}>
        <div><h2 style={{ fontSize: 16, fontWeight: 700 }}>{dataset.dataset_name}</h2><p style={{ color: "var(--text-muted)", fontSize: 13, marginTop: 5 }}>{dataset.metadata?.overview?.num_rows?.toLocaleString()} rows · {dataset.metadata?.overview?.num_cols} columns · {dataset.metadata?.overview?.memory_formatted}</p><p style={{ color: "var(--text-dim)", fontSize: 12, marginTop: 4 }}>Uploaded {new Date(dataset.created_at).toLocaleString()}</p></div>
        <div style={{ display: "flex", gap: 8 }}><button className="btn btn-primary" onClick={() => openDataset(dataset)}><Download size={15} /> Open dataset</button><button className="btn btn-secondary" title="Delete dataset" aria-label={`Delete ${dataset.dataset_name}`} onClick={() => remove(dataset)}><Trash2 size={15} /></button></div>
      </article>)}
    </div>}
  </section>;
}
