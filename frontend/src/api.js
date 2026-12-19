const API_BASE = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api/v1").replace(/\/$/, "");

async function request(path, options = {}) {
  const token = localStorage.getItem("insightai_token") || localStorage.getItem("mlworkbench_token");
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const detail = typeof data === "object" ? data.detail : data;
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return data;
}

export const api = {
  getAuthHeaders() {
    const token = localStorage.getItem("insightai_token") || localStorage.getItem("mlworkbench_token");
    return token ? { Authorization: `Bearer ${token}` } : {};
  },

  async signup(username, password) {
    return request("/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
  },

  async login(username, password) {
    const data = await request("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    localStorage.setItem("insightai_token", data.access_token);
    localStorage.setItem("insightai_user", username);
    localStorage.removeItem("mlworkbench_token");
    localStorage.removeItem("mlworkbench_user");
    return data;
  },

  logout() {
    localStorage.removeItem("insightai_token");
    localStorage.removeItem("insightai_user");
  },

  getUser() {
    return localStorage.getItem("insightai_user") || localStorage.getItem("mlworkbench_user");
  },

  isAuthenticated() {
    return !!(localStorage.getItem("insightai_token") || localStorage.getItem("mlworkbench_token"));
  },

  async runEda(file) {
    const formData = new FormData();
    formData.append("file", file);
    return request("/eda", { method: "POST", body: formData });
  },

  async downloadEdaReport(file) {
    const formData = new FormData();
    formData.append("file", file);
    const response = await fetch(`${API_BASE}/reports/eda`, {
      method: "POST",
      headers: this.getAuthHeaders(),
      body: formData,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Report generation failed");
    const blob = new Blob([data.html], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `eda_report_${file.name || "dataset"}.html`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  },

  async trainModel(file, modelName, features, label, params = null) {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("model_name", modelName);
    formData.append("features", features.join(","));
    formData.append("label", label);
    if (params) formData.append("model_params", JSON.stringify(params));
    return request("/models/train", { method: "POST", body: formData });
  },

  async predict(modelName, values) {
    return request(`/predictions/${encodeURIComponent(modelName)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(values),
    });
  },

  async getModels() {
    const data = await request("/models");
    return data.models || [];
  },
};
