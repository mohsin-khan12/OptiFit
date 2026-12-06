// Small wrapper around the OptiFit JSON API.

function toQuery(params) {
  const q = new URLSearchParams();
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v === undefined || v === null || v === "") return;
    (Array.isArray(v) ? v : [v]).forEach((x) => q.append(k, x));
  });
  const s = q.toString();
  return s ? `?${s}` : "";
}

export const LOGGED_OUT_EVENT = "optifit:logged-out";

async function request(path, options) {
  const res = await fetch(path, options);
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    window.dispatchEvent(new Event(LOGGED_OUT_EVENT));
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = Array.isArray(body.detail)
        ? body.detail.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ")
        : body.detail || detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json();
}

const post = (path, body) =>
  request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  facets: () => request("/api/facets"),
  products: (params) => request(`/api/products${toQuery(params)}`),
  product: (id) => request(`/api/products/${id}`),
  reviews: (id, sort = "newest") => request(`/api/products/${id}/reviews${toQuery({ sort })}`),
  addReview: (id, review) =>
    request(`/api/products/${id}/reviews`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(review),
    }),
  reviewSummary: (id) => request(`/api/products/${id}/review-summary`),
  compare: (ids) => request(`/api/compare${toQuery({ ids })}`),
  search: (params) => request(`/api/search${toQuery(params)}`),
  me: () => request("/api/auth/me"),
  login: (username, password) => post("/api/auth/login", { username, password }),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  favorites: () => request("/api/favorites"),
  save: (id) => request(`/api/favorites/${id}`, { method: "PUT" }),
  unsave: (id) => request(`/api/favorites/${id}`, { method: "DELETE" }),
  priceCheck: (refresh = false) =>
    request(`/api/favorites/price-check${refresh ? "?refresh=true" : ""}`, { method: "POST" }),
};

export const money = (n) =>
  n === null || n === undefined ? "Price not listed" : `$${Math.round(n).toLocaleString("en-US")}`;

export const priceText = (p) =>
  p.price_max && p.price_max > p.price ? `${money(p.price)} to ${money(p.price_max)}` : money(p.price);

export const mm = (n) => (n === null || n === undefined ? "–" : `${n % 1 ? n.toFixed(1) : n} mm`);
