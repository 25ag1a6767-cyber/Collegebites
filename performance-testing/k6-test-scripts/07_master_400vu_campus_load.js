import http from "k6/http";
import { check, sleep } from "k6";
import { Counter, Rate, Trend } from "k6/metrics";

/**
 * CollegeBites — 400 Concurrent Users Mixed Campus Rush Load Test
 *
 * Exercises a realistic campus lunch-hour traffic mix against a real PostgreSQL-backed
 * FastAPI instance:
 *   - 60% Customer public browsing (canteens, menu items, categories, live public board, queue ETA)
 *   - 20% Authenticated customer flows (my orders, active cart read, order history)
 *   - 12% Kitchen & pickup staff operational reads (kitchen active orders, operational token board)
 *   -  8% College Owner executive analytics reads (/api/owner/analytics/overview)
 */

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8010";
const PEAK_VUS = parseInt(__ENV.PEAK_VUS || "400", 10);

export const http4xx = new Counter("http_4xx_errors");
export const http5xx = new Counter("http_5xx_errors");
export const errorRate = new Rate("custom_error_rate");
export const browseLatency = new Trend("browse_ms", true);
export const customerLatency = new Trend("customer_ms", true);
export const staffLatency = new Trend("staff_ms", true);
export const ownerLatency = new Trend("owner_ms", true);

export const options = {
  stages: [
    { duration: "10s", target: Math.min(100, PEAK_VUS) },
    { duration: "15s", target: PEAK_VUS },
    { duration: "20s", target: PEAK_VUS },
    { duration: "5s", target: 0 },
  ],
  thresholds: {
    http_req_failed: ["rate<0.02"],
    http_req_duration: ["p(95)<2500"],
  },
};

export function setup() {
  const canteensRes = http.get(`${BASE_URL}/api/v1/canteens`, { timeout: "10s" });
  const canteens = canteensRes.status === 200 ? canteensRes.json() : [];
  const mainCanteen = canteens.find((c) => c.slug === "main-canteen") || canteens[0];
  const canteenId = mainCanteen ? mainCanteen.id : "";

  const login = (path, identifier, password) => {
    const r = http.post(
      `${BASE_URL}${path}`,
      JSON.stringify({ identifier, password }),
      { headers: { "Content-Type": "application/json" }, timeout: "10s" }
    );
    if (r.status === 200) {
      return r.json().access_token;
    }
    return "";
  };

  const studentToken = login("/api/v1/auth/login", "student@collegebites.edu", "Student@12345");
  const kitchenToken = login("/api/v1/auth/login", "kitchen@collegebites.edu", "Staff@12345");
  const ownerToken = login("/api/owner/auth/login", "owner@collegebites.edu", "Owner@12345");

  return { canteenId, studentToken, kitchenToken, ownerToken };
}

function recordResult(res, trend, label) {
  trend.add(res.timings.duration);
  if (res.status >= 400 && res.status < 500) http4xx.add(1);
  if (res.status >= 500 || res.status === 0) http5xx.add(1);
  const ok = check(res, {
    [`${label} status 200`]: (r) => r.status === 200,
  });
  errorRate.add(!ok);
}

export default function (data) {
  const roll = Math.random();
  const cid = data.canteenId;

  if (roll < 0.60) {
    const publicRoutes = [
      "/health",
      "/api/v1/canteens",
      "/api/v1/board",
      "/api/v1/pickup/public-board",
      ...(cid
        ? [
            `/api/v1/menus/canteens/${cid}/items`,
            `/api/v1/menus/canteens/${cid}/categories`,
            `/api/v1/queue/canteens/${cid}`,
          ]
        : []),
    ];
    const path = publicRoutes[Math.floor(Math.random() * publicRoutes.length)];
    const res = http.get(`${BASE_URL}${path}`, { timeout: "15s", tags: { group: "public_browse" } });
    recordResult(res, browseLatency, "public_browse");
  } else if (roll < 0.80 && data.studentToken) {
    const headers = { Authorization: `Bearer ${data.studentToken}` };
    const custRoutes = [
      "/api/v1/orders/my",
      "/api/v1/tokens/receipts/my",
      ...(cid ? [`/api/v1/carts?canteen_id=${cid}`] : []),
    ];
    const path = custRoutes[Math.floor(Math.random() * custRoutes.length)];
    const res = http.get(`${BASE_URL}${path}`, { headers, timeout: "15s", tags: { group: "customer" } });
    recordResult(res, customerLatency, "customer");
  } else if (roll < 0.92 && data.kitchenToken && cid) {
    const headers = { Authorization: `Bearer ${data.kitchenToken}` };
    const staffRoutes = [
      `/api/v1/kitchen/canteens/${cid}/orders`,
      `/api/v1/pickup/board/${cid}`,
    ];
    const path = staffRoutes[Math.floor(Math.random() * staffRoutes.length)];
    const res = http.get(`${BASE_URL}${path}`, { headers, timeout: "15s", tags: { group: "staff" } });
    recordResult(res, staffLatency, "staff");
  } else if (data.ownerToken) {
    const headers = { Authorization: `Bearer ${data.ownerToken}` };
    const res = http.get(`${BASE_URL}/api/owner/analytics/overview`, {
      headers,
      timeout: "15s",
      tags: { group: "owner" },
    });
    recordResult(res, ownerLatency, "owner");
  }

  sleep(0.2 + Math.random() * 0.3);
}

