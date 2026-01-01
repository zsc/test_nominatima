import time
import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"

# Nominatim 公共服务要求：提供可识别的 User-Agent，且不要高频请求（<= 1 req/s）
# 你可以把邮箱/项目名写进去，便于对方联系你（非强制，但很推荐）。
HEADERS = {
    "User-Agent": "osm-debug-route/1.0 (contact: shuchang.zhou@gmail.com)"
}

def geocode(query: str, countrycodes: str = "cn", limit: int = 1):
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": str(limit),
        "addressdetails": "1",
        "countrycodes": countrycodes,
    }
    r = requests.get(NOMINATIM_URL, params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    data = r.json()
    if not data:
        return None
    top = data[0]
    # Nominatim 返回的是字符串形式的 lat/lon
    lat = float(top["lat"])
    lon = float(top["lon"])
    display_name = top.get("display_name", query)
    return lat, lon, display_name

def geocode_with_fallback(candidates):
    for q in candidates:
        res = geocode(q)
        if res:
            return q, res
        time.sleep(1.1)  # 遵守 Nominatim <= 1 req/s
    return None, None

def osrm_route(start_lat, start_lon, end_lat, end_lon):
    coords = f"{start_lon},{start_lat};{end_lon},{end_lat}"  # OSRM 是 lon,lat
    params = {
        "steps": "true",
        "geometries": "geojson",
        "overview": "full",
    }
    url = f"{OSRM_ROUTE_URL}/{coords}"
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    return r.json()

def pretty_maneuver(step):
    m = step.get("maneuver", {}) or {}
    t = m.get("type", "")
    mod = m.get("modifier", "")
    name = step.get("name", "")
    # 简单翻译一下（只做调试展示用）
    mod_cn = {
        "left": "左转",
        "right": "右转",
        "straight": "直行",
        "slight left": "向左前方",
        "slight right": "向右前方",
        "sharp left": "向左急转",
        "sharp right": "向右急转",
        "uturn": "掉头",
    }.get(mod, mod)

    type_cn = {
        "depart": "出发",
        "arrive": "到达",
        "turn": "转向",
        "new name": "继续（道路改名）",
        "merge": "并入",
        "on ramp": "上匝道",
        "off ramp": "下匝道",
        "fork": "分叉",
        "roundabout": "进入环岛",
        "rotary": "进入环岛",
        "roundabout turn": "环岛转向",
        "end of road": "到道路尽头",
        "continue": "继续",
    }.get(t, t)

    if t in ("depart", "arrive"):
        return f"{type_cn}（{name}）".strip()
    if mod_cn:
        return f"{type_cn}：{mod_cn} 进入 {name}".strip()
    return f"{type_cn}：进入 {name}".strip()

def main():
    start_candidates = [
        "北京 中湾国际",
        "中湾国际 北京",
        "中湾国际大厦 北京",  # 如果你知道更精确名称/区县，放这里更稳
    ]
    end_candidates = [
        "北京大兴国际机场",
        "Beijing Daxing International Airport",
    ]

    start_q, start = geocode_with_fallback(start_candidates)
    if not start:
        raise RuntimeError("起点没地理编码到：请把“中湾国际”的更精确地址（区/路/门牌）加到候选列表里。")

    time.sleep(1.1)  # 再次遵守 Nominatim 频率
    end_q, end = geocode_with_fallback(end_candidates)
    if not end:
        raise RuntimeError("终点没地理编码到：请检查机场名称或网络。")

    s_lat, s_lon, s_name = start
    e_lat, e_lon, e_name = end

    print("起点查询:", start_q)
    print("起点命中:", s_name, f"({s_lat:.6f}, {s_lon:.6f})")
    print("终点查询:", end_q)
    print("终点命中:", e_name, f"({e_lat:.6f}, {e_lon:.6f})")
    print()

    route_json = osrm_route(s_lat, s_lon, e_lat, e_lon)
    if route_json.get("code") != "Ok":
        raise RuntimeError(f"OSRM 路由失败：{route_json}")

    route = route_json["routes"][0]
    dist_km = route["distance"] / 1000.0
    dur_min = route["duration"] / 60.0
    print(f"总里程：{dist_km:.2f} km")
    print(f"预计用时：{dur_min:.1f} 分钟")
    print()

    # 打印前 25 条导航指令（调试用）
    steps_printed = 0
    for leg in route.get("legs", []):
        for step in leg.get("steps", []):
            steps_printed += 1
            d = step.get("distance", 0.0)
            print(f"{steps_printed:02d}. {pretty_maneuver(step)}  (约 {d:.0f} m)")
            if steps_printed >= 25:
                break
        if steps_printed >= 25:
            break

    # 如果你想拿到路线线条（GeoJSON LineString）：
    geom = route.get("geometry")
    if geom and geom.get("type") == "LineString":
        print("\nGeoJSON 坐标点数：", len(geom.get("coordinates", [])))

if __name__ == "__main__":
    main()

