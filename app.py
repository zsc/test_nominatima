import time
import threading
from typing import Dict, Any, Tuple, Optional

import requests
from flask import Flask, request, jsonify, Response

app = Flask(__name__)

NOMINATIM_SEARCH = "https://nominatim.openstreetmap.org/search"
OSRM_ROUTE = "https://router.project-osrm.org/route/v1/driving"

# ---- Nominatim rate limit (<= 1 req/s) ----
_rate_lock = threading.Lock()
_last_nominatim_ts = 0.0


def _sleep_for_nominatim(min_interval_sec: float = 1.05) -> None:
    global _last_nominatim_ts
    with _rate_lock:
        now = time.time()
        wait = (_last_nominatim_ts + min_interval_sec) - now
        if wait > 0:
            time.sleep(wait)
        _last_nominatim_ts = time.time()


def geocode_nominatim(query: str, email: str, countrycodes: str = "cn") -> Tuple[float, float, str]:
    """
    Geocode with Nominatim (public instance). We:
    - include email as query param (optional but helpful)
    - set a custom, contactable User-Agent
    - limit to 1 req/s
    """
    _sleep_for_nominatim()

    headers = {
        "User-Agent": f"osm-flask-demo/1.0 ({email})" if email else "osm-flask-demo/1.0",
        "Accept": "application/json",
    }
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": "1",
        "addressdetails": "1",
        "countrycodes": countrycodes,
    }
    if email:
        params["email"] = email

    r = requests.get(NOMINATIM_SEARCH, params=params, headers=headers, timeout=20)
    r.raise_for_status()
    data = r.json()
    if not data:
        raise ValueError(f"Nominatim 无结果：{query}")

    top = data[0]
    lat = float(top["lat"])
    lon = float(top["lon"])
    name = top.get("display_name", query)
    return lat, lon, name


def route_osrm(s_lat: float, s_lon: float, e_lat: float, e_lon: float) -> Dict[str, Any]:
    coords = f"{s_lon},{s_lat};{e_lon},{e_lat}"  # OSRM expects lon,lat
    params = {"steps": "true", "geometries": "geojson", "overview": "full"}
    url = f"{OSRM_ROUTE}/{coords}"
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise ValueError(f"OSRM 路由失败：{data}")
    return data["routes"][0]


@app.get("/")
def index() -> Response:
    # 单文件 HTML（前端 Leaflet 画路线）
    html = r"""
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>OSM 路线 Demo（Flask 代理 Nominatim + OSRM + Leaflet）</title>

  <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.css">
  <script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.js"></script>

  <style>
    html, body { height: 100%; margin: 0; }
    body { font-family: system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
    #app { display: grid; grid-template-rows: auto 1fr; height: 100%; }
    #top {
      display: grid;
      grid-template-columns: 1fr 1fr 280px auto;
      gap: 10px;
      padding: 10px;
      border-bottom: 1px solid #eee;
      align-items: end;
    }
    label { display: block; font-size: 12px; color: #555; margin-bottom: 4px; }
    input {
      width: 100%; box-sizing: border-box;
      padding: 8px 10px; border: 1px solid #ddd; border-radius: 8px; outline: none;
    }
    button {
      padding: 9px 12px; border: 1px solid #ddd; background: #fff;
      border-radius: 10px; cursor: pointer;
    }
    button:hover { background: #f7f7f7; }
    #content { display: grid; grid-template-columns: 1fr 380px; height: 100%; }
    #map { height: 100%; }
    #panel { border-left: 1px solid #eee; padding: 10px; overflow: auto; }
    #status { font-size: 13px; color: #444; margin-bottom: 8px; }
    #summary { font-size: 13px; color: #222; margin: 8px 0 10px; }
    #steps { font-size: 12px; line-height: 1.45; padding-left: 18px; }
    .hint { font-size: 12px; color: #666; margin-top: 6px; }
    code.small { font-size: 12px; }
  </style>
</head>

<body>
<div id="app">
  <div id="top">
    <div>
      <label>起点</label>
      <input id="start" value="北京 中湾国际">
    </div>
    <div>
      <label>终点</label>
      <input id="end" value="北京大兴国际机场">
    </div>
    <div>
      <label>Email（后端会写进 Nominatim email= & User-Agent）</label>
      <input id="email" placeholder="your_name@example.com">
    </div>
    <div>
      <button id="go">规划路线</button>
      <div class="hint">提示：如果“中湾国际”不唯一，写更具体（区/路名/楼名）更稳。</div>
    </div>
  </div>

  <div id="content">
    <div id="map"></div>
    <div id="panel">
      <div id="status">准备就绪。</div>
      <div id="summary"></div>
      <ol id="steps"></ol>
      <hr>
      <div class="hint">
        说明：浏览器不能自定义 User-Agent，所以这里由 Flask 代你请求 Nominatim（可带 email / UA），再返回结果给前端。
      </div>
      <div class="hint">
        调试：打开 Console 可看后端返回的 JSON。
      </div>
    </div>
  </div>
</div>

<script>
  // ---- Map init ----
  const map = L.map("map").setView([39.9042, 116.4074], 10);

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors'
  }).addTo(map);

  let startMarker = null, endMarker = null, routeLine = null;

  const statusEl = document.getElementById("status");
  const summaryEl = document.getElementById("summary");
  const stepsEl = document.getElementById("steps");

  function setStatus(msg) { statusEl.textContent = msg; }

  function clearLayers() {
    summaryEl.textContent = "";
    stepsEl.innerHTML = "";
    if (startMarker) { map.removeLayer(startMarker); startMarker = null; }
    if (endMarker) { map.removeLayer(endMarker); endMarker = null; }
    if (routeLine) { map.removeLayer(routeLine); routeLine = null; }
  }

  function fmtKm(m) { return (m/1000).toFixed(2) + " km"; }
  function fmtMin(s) { return (s/60).toFixed(1) + " 分"; }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({
      "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"
    }[c]));
  }

  function maneuverText(step) {
    const m = step.maneuver || {};
    const t = m.type || "";
    const mod = m.modifier || "";
    const name = step.name || "";
    return [t, mod, name ? ("→ " + name) : ""].filter(Boolean).join(" ");
  }

  async function plan() {
    const start = document.getElementById("start").value.trim();
    const end = document.getElementById("end").value.trim();
    const email = document.getElementById("email").value.trim();

    if (!start || !end) return;

    clearLayers();
    setStatus("请求后端规划中…（会调用 Nominatim + OSRM）");

    const resp = await fetch("/api/route", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({ start, end, email })
    });

    const data = await resp.json();
    console.log("API /api/route:", data);

    if (!resp.ok) {
      setStatus("❌ 失败：" + (data.error || ("HTTP " + resp.status)));
      return;
    }

    setStatus("绘制中…");

    const s = data.start;
    const e = data.end;
    const route = data.route;

    startMarker = L.marker([s.lat, s.lon]).addTo(map).bindPopup("起点：" + s.name);
    endMarker = L.marker([e.lat, e.lon]).addTo(map).bindPopup("终点：" + e.name);

    // route.geometry is GeoJSON LineString with [lon,lat]
    routeLine = L.geoJSON(route.geometry, { style: { weight: 5, opacity: 0.85 } }).addTo(map);
    map.fitBounds(routeLine.getBounds().pad(0.15));

    summaryEl.innerHTML = `
      <div><b>起点：</b>${escapeHtml(s.name)} <code class="small">(${s.lat.toFixed(6)}, ${s.lon.toFixed(6)})</code></div>
      <div><b>终点：</b>${escapeHtml(e.name)} <code class="small">(${e.lat.toFixed(6)}, ${e.lon.toFixed(6)})</code></div>
      <div style="margin-top:6px;"><b>总里程：</b>${fmtKm(route.distance)}　<b>预计用时：</b>${fmtMin(route.duration)}</div>
    `;

    stepsEl.innerHTML = "";
    const steps = data.steps || [];
    for (let i = 0; i < steps.length; i++) {
      const li = document.createElement("li");
      li.textContent = `${maneuverText(steps[i])}（约 ${Math.round(steps[i].distance || 0)} m）`;
      stepsEl.appendChild(li);
    }

    setStatus("完成 ✅");
  }

  document.getElementById("go").addEventListener("click", plan);
  plan(); // auto-run once
</script>
</body>
</html>
"""
    return Response(html, mimetype="text/html; charset=utf-8")


@app.post("/api/route")
def api_route():
    try:
        payload = request.get_json(force=True, silent=False) or {}
        start_q = (payload.get("start") or "").strip()
        end_q = (payload.get("end") or "").strip()
        email = (payload.get("email") or "").strip()

        if not start_q or not end_q:
            return jsonify({"error": "start/end 不能为空"}), 400

        # 建议填 email（可联系、也更像“正常客户端”）
        if not email or "@" not in email:
            return jsonify({"error": "请填写一个可联系的 email（会用于 Nominatim email= 与 User-Agent）"}), 400

        start_lat, start_lon, start_name = geocode_nominatim(start_q, email=email)
        end_lat, end_lon, end_name = geocode_nominatim(end_q, email=email)

        route = route_osrm(start_lat, start_lon, end_lat, end_lon)

        # 取前 60 步（避免返回太大）
        steps = []
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                steps.append({
                    "distance": step.get("distance", 0.0),
                    "name": step.get("name", ""),
                    "maneuver": step.get("maneuver", {}),
                })
                if len(steps) >= 60:
                    break
            if len(steps) >= 60:
                break

        return jsonify({
            "start": {"lat": start_lat, "lon": start_lon, "name": start_name},
            "end": {"lat": end_lat, "lon": end_lon, "name": end_name},
            "route": {
                "distance": route.get("distance", 0.0),
                "duration": route.get("duration", 0.0),
                "geometry": route.get("geometry", {}),
            },
            "steps": steps,
        })

    except requests.HTTPError as e:
        # 把上游状态码回传一下更直观
        status = getattr(e.response, "status_code", 502) or 502
        return jsonify({"error": f"上游 HTTP 错误：{str(e)}"}), status
    except Exception as e:
        return jsonify({"error": f"失败：{str(e)}"}), 500


if __name__ == "__main__":
    # 本地运行：python3 app.py
    app.run(host="0.0.0.0", port=8888, debug=True)

