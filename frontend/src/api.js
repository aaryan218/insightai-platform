const API_BASE = (import.meta.env.VITE_API_BASE_URL || "/api/v1").replace(/\/$/, "");
const API_ROOT = API_BASE.endsWith("/api/v1") ? API_BASE.slice(0, -7) : "";

function formatErrorDetail(detail, fallback) {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item?.msg) {
          const field = Array.isArray(item.loc) ? item.loc.filter((part) => part !== "body").join(".") : "";
          return field ? `${field}: ${item.msg}` : item.msg;
        }
        return "Invalid request";
      })
      .join("; ");
  }
  if (detail && typeof detail === "object") {
    return detail.message || detail.msg || JSON.stringify(detail);
  }
  return fallback;
}

async function request(path, options = {}, baseUrl = API_BASE) {
  const token = localStorage.getItem("insightai_token") || localStorage.getItem("mlworkbench_token");
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;

  let res;
  try {
    res = await fetch(`${baseUrl}${path}`, { ...options, headers });
  } catch {
    throw new Error("Unable to reach the InsightAI server. Please confirm the backend is running on port 8000.");
  }

  const contentType = res.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const error = new Error(formatErrorDetail(typeof data === "object" ? data.detail : data, `Request failed (${res.status})`));
    error.status = res.status;
    throw error;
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
    const options = { method: "POST", body: formData };
    try {
      return await request("/eda", options);
    } catch (error) {
      if (error.status !== 404 || !API_ROOT) throw error;
      try {
        return await request("/eda", options, API_ROOT);
      } catch (legacyError) {
        if (legacyError.status === 404) {
          const routeError = new Error("EDA endpoint was not found. Check VITE_API_BASE_URL and restart the backend.");
          routeError.status = 404;
          throw routeError;
        }
        throw legacyError;
      }
    }
  },

  async saveDataset(file) {
    const formData = new FormData();
    formData.append("file", file);
    return request("/datasets", { method: "POST", body: formData });
  },

  async listDatasets() {
    const data = await request("/datasets");
    return data.datasets || [];
  },

  async getDatasetPreview(datasetId, limit = 100) {
    return request(`/datasets/${datasetId}/preview?limit=${limit}`);
  },

  async downloadDataset(datasetId, filename = "dataset.csv") {
    const response = await fetch(`${API_BASE}/datasets/${datasetId}/download`, {
      headers: this.getAuthHeaders(),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(formatErrorDetail(data.detail, "Dataset download failed"));
    }
    return new File([await response.blob()], filename, { type: "text/csv" });
  },

  async deleteDataset(datasetId) {
    return request(`/datasets/${datasetId}`, { method: "DELETE" });
  },

  async previewCleaning(datasetId, operations) {
    return request(`/cleaning/${datasetId}/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ operations }),
    });
  },

  async applyCleaning(datasetId, operations) {
    return request(`/cleaning/${datasetId}/apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ operations }),
    });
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
    if (!response.ok) {
      throw new Error(formatErrorDetail(data.detail, `Report generation failed (${response.status})`));
    }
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
