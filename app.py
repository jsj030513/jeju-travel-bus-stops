"""한적한 제주 길잡이 — 개인용 대체 여행지 추천 앱 (Streamlit).

실행: python -m streamlit run app.py
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import streamlit as st

import live_providers as live
from recommender import (
    ACTIVITY_LABELS, AMENITY_LABELS, BUS_STOPS_META_PATH, BUS_STOPS_PATH, KST, RADIUS_KM,
    Constraints, TTLCache, bus_stop_provenance, distance_line, fmt_straight_distance,
    kakao_route_url, kakao_transit_url, load_bus_stops, load_data, provenance_rows, rank,
    rank_by_distance, split_by_activity, stop_line,
)

APP_NAME = "한적한 제주 길잡이"
st.set_page_config(page_title=APP_NAME, page_icon="🧭", layout="centered",
                   initial_sidebar_state="collapsed")

CSS = """
<style>
.block-container { padding-top: 3.2rem; padding-bottom: 3rem; max-width: 720px; }
.hero { border-radius: 16px; padding: 18px 18px 14px;
        background: linear-gradient(135deg, #0e5e6f 0%, #2a8f7a 60%, #e0b65a 140%);
        color: #fff; margin-bottom: 12px; }
.hero h1 { font-size: 1.6rem; margin: 0 0 4px; padding: 0; color: #fff; line-height: 1.25; }
.hero p { margin: 0; font-size: .95rem; opacity: .95; }
.badge { display: inline-block; font-size: .75rem; font-weight: 700; padding: 2px 8px;
         border-radius: 999px; background: #fff3cd; color: #6b4e00; margin-top: 8px; }
.fact { margin: 2px 0; font-size: .95rem; line-height: 1.45; overflow-wrap: anywhere; }
.muted { color: #6b7280; font-size: .85rem; }
.stButton button, .stLinkButton a { min-height: 48px; white-space: normal; }
.stButton button:focus-visible, .stLinkButton a:focus-visible {
  outline: 3px solid #f59e0b !important; outline-offset: 2px; }
@media (max-width: 640px) {
  .block-container { padding-top: 2.9rem; padding-left: 1rem; padding-right: 1rem; }
  .hero { padding: 12px 14px 10px; margin-bottom: 8px; }
  .hero h1 { font-size: 1.3rem; }
  .hero p { font-size: .88rem; }
}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

DATA = load_data()
META = DATA["_meta"]
ORIGINS = {o["id"]: o for o in DATA["origins"]}
PLACES = DATA["places"]
MODES = {"basic": "기본 추천", "custom": "맞춤 추천", "activity": "활동 추천"}
TRANSPORTS = {"car": "🚗 자동차", "bus": "🚌 버스", "walk": "🚶 도보", "bicycle": "🚲 자전거"}
TRANSPORT_NAMES = {"car": "자동차", "bus": "버스", "walk": "도보", "bicycle": "자전거"}
DISTANCE_MODES = ("walk", "bicycle")
ROUTE_BUTTON_TEXT = {"walk": "도보 길찾기", "bicycle": "카카오맵에서 자전거 경로 확인"}
ROUTE_BUTTON = {"walk": "🚶 " + ROUTE_BUTTON_TEXT["walk"], "bicycle": "🚲 " + ROUTE_BUTTON_TEXT["bicycle"]}
BIKE_WEB_NOTICE = "모바일 웹에서는 자동차 경로가 열릴 수 있어요. 자전거 경로는 카카오맵 앱이나 PC에서 확인하세요."
CONDITIONS_CHANGED = "조건이 바뀌었어요. 추천 받기를 눌러 새 결과를 확인하세요."
STOP_GUIDE = "정류장까지의 직선거리입니다. 실제 승하차 정류장과 도보 경로는 카카오맵에서 확인하세요."


@st.cache_resource
def bus_stops():
    # 테스트용으로 경로를 바꿀 수 있다. 읽기에 실패하면 (None, None) → 정류장 안내만 '정보 없음'.
    path = Path(os.environ.get("JEJU_BUS_STOPS_PATH", BUS_STOPS_PATH))
    meta = Path(os.environ.get("JEJU_BUS_STOPS_META_PATH", BUS_STOPS_META_PATH))
    return load_bus_stops(path, meta)

ss = st.session_state
ss.setdefault("page", "home")
ss.setdefault("live_cache", TTLCache(ttl=timedelta(minutes=10)))
ss.setdefault("refreshed_at", None)


# ---------------------------------------------------------------- 네비게이션
def go(page: str, reset: bool = False):
    if reset:
        for k in [k for k in ss.keys() if k.startswith(f"{page}_")]:
            del ss[k]
    ss.page = page


def start_basic_from_home():
    go("basic", reset=True)  # 이전 결과·출발지 선택을 지우고 다시 고르게 한다


GPS_RADIUS_KM = 15

GPS_BUTTON = st.components.v2.component(
    "jeju_use_location",
    html='<button type="button">내 위치 사용</button><span role="status"></span>',
    css="""
        button { min-height: 48px; padding: .45rem .9rem; border: 1px solid var(--st-border-color);
                 border-radius: .5rem; background: var(--st-background-color);
                 color: var(--st-text-color); cursor: pointer; font: inherit; }
        button:focus-visible { outline: 2px solid var(--st-primary-color); }
        span { margin-inline-start: .5rem; }
    """,
    js="""
        export default function({parentElement, setTriggerValue}) {
            const button = parentElement.querySelector("button");
            const status = parentElement.querySelector("span");
            const done = value => {
                button.disabled = false;
                status.textContent = "";
                setTriggerValue("location", value);
            };
            button.onclick = () => {
                if (!navigator.geolocation) {
                    done({error: "unavailable"});
                    return;
                }
                button.disabled = true;
                status.textContent = "위치 확인 중";
                navigator.geolocation.getCurrentPosition(
                    ({coords}) => done({
                        lat: Number(coords.latitude.toFixed(5)),
                        lng: Number(coords.longitude.toFixed(5))
                    }),
                    error => done({error: error.code === 1 ? "denied" : "unavailable"}),
                    {enableHighAccuracy: true, timeout: 10000, maximumAge: 0}
                );
            };
        }
    """,
)


def gps_origin(payload):
    if not isinstance(payload, dict):
        return None
    lat, lng = payload.get("lat"), payload.get("lng")
    if not (type(lat) in (int, float) and type(lng) in (int, float)
            and -90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return {"id": "gps", "name": "내 위치", "lat": lat, "lng": lng}


# ---------------------------------------------------------------- 공통 위젯
def origin_select(prefix: str):
    ids = list(ORIGINS)
    return st.selectbox("출발지 (목록에서 선택)", ids, index=None,
                        format_func=lambda i: ORIGINS[i]["name"],
                        placeholder="출발지를 고르세요", key=f"{prefix}_origin")


def constraint_inputs(prefix: str, with_minutes: bool = True) -> Constraints:
    budget = st.radio("예산", ["상관없음", "무료만"], horizontal=True, key=f"{prefix}_budget")
    amen = st.multiselect("꼭 필요한 편의시설", list(AMENITY_LABELS),
                          format_func=AMENITY_LABELS.get, placeholder="필요 없음",
                          key=f"{prefix}_amen")
    pets = st.checkbox("반려동물 동반", key=f"{prefix}_pets")
    minutes = st.slider("최대 이동 시간(자동차 기준, 분)", 10, 90, 45, 5,
                        key=f"{prefix}_minutes") if with_minutes else 45
    return Constraints(max_fee_level=0 if budget == "무료만" else None,
                       amenities=amen, pets=pets, max_car_minutes=minutes)


def back_home():
    st.button("← 홈으로", key=f"back_{ss.page}", on_click=go, args=("home",))


def example_banner():
    st.caption("관광지 정보는 예시입니다. 버스 정류장 위치는 공공데이터를 사용합니다.")


def safety_notice():
    with st.expander("안전 안내", icon="⚠️"):
        st.markdown(
            "- 출발 전 기상청 예보와 기상특보를 직접 확인하세요. 강풍·풍랑 특보 때는 해안·오름 방문을 미루세요.\n"
            "- 해수욕장은 운영 기간·시간 밖에는 안전요원이 없을 수 있습니다. 입수 가능 여부를 현장에서 확인하세요.\n"
            "- 오름·숲길은 일몰 전에 내려오고, 지정된 탐방로만 이용하세요.\n"
            "- 운전 중에는 휴대폰을 조작하지 말고, 길찾기는 출발 전에 열어 두세요.")


def refresh_box(prefix: str, by_distance: bool = False):
    con = live.connected()
    if not (con.get("forecast") or con.get("alert") or (not by_distance and con.get("traffic"))):
        return
    c1, c2 = st.columns([1, 2], vertical_alignment="center")
    if by_distance:
        if c1.button("날씨 다시 조회", key=f"{prefix}_refresh"):
            ss.refreshed_at = datetime.now(KST)
        note = ("방문일 예보와 기상특보만 다시 조회합니다. "
                "후보 순서는 출발지와의 직선거리로 정하므로 다시 조회해도 바뀌지 않습니다.")
    else:
        if c1.button("교통·날씨 다시 조회", key=f"{prefix}_refresh"):
            ss.refreshed_at = datetime.now(KST)
        note = ("현재 교통, 방문일 예보, 기상특보만 다시 조회합니다. "
                "추천 순위는 저장 경로와 과거 방문 수요로 정하므로 다시 조회해도 바뀌지 않습니다.")
    c2.markdown(f"<div class='muted'>{note}</div>", unsafe_allow_html=True)


# ---------------------------------------------------------------- 카드
def live_values(origin, place, visit_day, with_traffic: bool = True):
    cache: TTLCache = ss.live_cache
    traffic = cache.get_or_fetch(("traffic", origin["id"], place["id"]),
                                 lambda: live.fetch_traffic_minutes(origin, place)) if with_traffic else None
    forecast = cache.get_or_fetch(("forecast", place["id"], visit_day.isoformat()),
                                  lambda: live.fetch_forecast(place, visit_day))
    alert = cache.get_or_fetch(("alert",), live.fetch_weather_alert)
    return traffic, forecast, alert


def render_card(label: str, origin: dict, place: dict, minutes: Optional[int], visit_day: date,
                transport: str = "car", km: Optional[float] = None):
    by_distance = km is not None
    traffic, forecast, alert = live_values(origin, place, visit_day, with_traffic=not by_distance)
    with st.container(border=True):
        tags = " · ".join(ACTIVITY_LABELS[a] for a in place.get("activities", []))
        st.markdown(f"**{label} {place['name']}**  \n<span class='muted'>{tags}</span>",
                    unsafe_allow_html=True)

        facts = []
        if by_distance:
            # 직선거리 바로 아래에 길찾기 버튼. 경로 거리·소요시간으로 환산하지 않는다.
            st.markdown(f"<p class='fact'>📏 {distance_line(km, place)}</p>", unsafe_allow_html=True)
            st.link_button(ROUTE_BUTTON.get(transport, "🧭 카카오맵 길찾기"),
                           kakao_route_url(transport, origin, place),
                           type="primary", width="stretch")
        elif transport == "bus":
            facts.append(f"<span class='muted'>참고: 자동차 약 {minutes}분 (예시)</span>")
            facts.append("🚏 " + stop_line("관광지", place, bus_stops()[0]))
        elif traffic:
            facts.append(f"🚗 현재 교통 약 {traffic.value}분 <span class='muted'>(조회 {traffic.fetched_at:%H:%M} KST)</span>")
        else:
            facts.append(f"🚗 자동차 약 {minutes}분 <span class='muted'>(예시)</span>")
        if forecast:
            facts.append(f"🌤️ {visit_day:%m/%d} 예보: {forecast.value}")
        if alert:
            facts.append(f"⚠️ 기상특보: {alert.value}")
        checked = place.get("operating_checked_on")
        facts.append("🕘 운영·요금: " + (f"확인일 {checked}" if checked else "방문 전 확인 필요") +
                     " <span class='muted'>(예시 데이터)</span>")
        st.markdown("".join(f"<p class='fact'>{f}</p>" for f in facts), unsafe_allow_html=True)

        if transport == "bus":
            st.link_button("🚌 버스·대중교통 길찾기", kakao_transit_url(origin, place),
                           type="primary", width="stretch")
        elif not by_distance:
            st.link_button("🧭 카카오맵 길찾기", kakao_route_url("car", origin, place), type="primary", width="stretch")

        with st.expander("데이터 출처·시점 자세히"):
            rows = provenance_rows(META, origin, place, minutes or 0, traffic, forecast, alert, visit_day)
            if by_distance:
                rows = [r for r in rows if r["항목"] not in ("저장 경로(자동차)", "현재 교통")]
                rows.insert(1, {"항목": "출발지 직선거리", "값": fmt_straight_distance(km).replace("직선 ", ""),
                                "출처": "출발지와 관광지 근사 좌표 사이의 직선거리",
                                "시점": "실제 경로 거리·소요시간 아님"})
            if transport == "bus":
                rows.append(bus_stop_provenance(bus_stops()[1]))
            st.markdown("\n".join(
                f"- **{r['항목']}**: {r['값']}  \n  <span class='muted'>출처: {r['출처']} · {r['시점']}</span>"
                for r in rows), unsafe_allow_html=True)


# ---------------------------------------------------------------- 화면
def page_home():
    st.markdown(
        f"<div class='hero'><h1>{APP_NAME}</h1>"
        "<p>붐비는 곳 대신, 가까운 한적한 곳을 찾아 바로 길찾기까지.</p>"
        "<span class='badge'>예시 데이터로 동작 중</span></div>", unsafe_allow_html=True)
    st.button("📍 근처 대체 여행지 찾기", type="primary", width="stretch",
              key="home_start", on_click=start_basic_from_home)
    st.markdown("<div class='muted' style='margin:6px 0 2px'>추천 방식 고르기</div>",
                unsafe_allow_html=True)
    st.button("기본 추천 — 가까운 한적한 곳", width="stretch", key="home_basic",
              on_click=go, args=("basic",))
    st.button("맞춤 추천 — 교통수단·예산·편의시설", width="stretch", key="home_custom",
              on_click=go, args=("custom",))
    st.button("활동 추천 — 하고 싶은 것으로 찾기", width="stretch", key="home_activity",
              on_click=go, args=("activity",))
    safety_notice()
    example_banner()


def page_basic():
    back_home()
    st.subheader("기본 추천")
    st.caption("위치를 허용하면 주변 장소를 찾습니다. 길찾기를 누르면 출발 좌표가 카카오맵으로 전달됩니다.")
    gps = GPS_BUTTON(key="basic_gps", on_location_change=lambda: None).location
    with st.form("basic_form"):
        oid = origin_select("basic")
        visit = st.date_input("방문일", value=date.today(), key="basic_visit")
        ok = st.form_submit_button("추천 받기", type="primary", width="stretch")
    if gps is not None:
        point = gps_origin(gps)
        if point:
            ss.basic_result = {"gps": point, "visit": visit}
        else:
            ss.pop("basic_result", None)
            st.info("위치를 가져오지 못했어요. 다시 시도하거나 목록에서 출발지를 골라 주세요.")
    if ok:
        if oid is None:
            st.warning("출발지를 골라 주세요.")
        else:
            ss.basic_result = {"origin": oid, "visit": visit}
    res = ss.get("basic_result")
    if not res:
        safety_notice()
        return
    if "gps" in res:
        origin = res["gps"]
        nearby, _ = rank_by_distance(origin, PLACES, Constraints(), GPS_RADIUS_KM)
        example_banner()
        st.markdown(f"#### 내 위치에서 가까운 여행지 {min(len(nearby), 5)}곳")
        if not nearby:
            st.info(f"직선 {GPS_RADIUS_KM}km 안에 등록된 여행지가 없어요. 목록에서 제주 출발지를 고를 수 있어요.")
        for i, (place, km) in enumerate(nearby[:5], 1):
            render_card(f"{i}.", origin, place, None, res["visit"], km=km)
        safety_notice()
        return
    origin = ORIGINS[res["origin"]]
    ranked = rank(origin, PLACES, Constraints(max_car_minutes=45))[:5]
    example_banner()
    refresh_box("basic")
    st.markdown(f"#### {origin['name']} 근처 대체 여행지 {len(ranked)}곳")
    if not ranked:
        st.warning("45분 안에 갈 수 있는 후보가 없어요.")
    for i, (p, m) in enumerate(ranked, 1):
        render_card(f"{i}.", origin, p, m, res["visit"])
    safety_notice()


def custom_conditions(oid, transport, visit, c: Constraints, radius) -> tuple:
    """추천에 쓰는 조건 묶음. 마지막 추천 때와 다르면 이전 결과를 숨긴다."""
    limit = ("radius_km", radius) if transport in DISTANCE_MODES else ("car_minutes", c.max_car_minutes)
    return (oid, transport, visit.isoformat() if visit else None, c.max_fee_level,
            tuple(sorted(c.amenities)), bool(c.pets), limit)


def page_custom():
    back_home()
    st.subheader("맞춤 추천")
    oid = origin_select("custom")
    transport = st.radio("이동 수단", list(TRANSPORTS), horizontal=True, key="custom_transport",
                         format_func=TRANSPORTS.get)
    if transport == "bus":
        st.info("버스를 골라도 **추천 순위는 자동차 저장 경로(예시 추정) 기준**으로 정해집니다. "
                "버스 경로는 카카오맵에서 확인하세요.", icon="🚌")
    elif transport in DISTANCE_MODES:
        name = TRANSPORT_NAMES[transport]
        st.caption(f"{name} 추천은 출발지에서 가까운 순으로 표시해요.")
    visit = st.date_input("방문일", value=date.today(), key="custom_visit")
    by_distance = transport in DISTANCE_MODES
    c = constraint_inputs("custom", with_minutes=not by_distance)
    radius = None
    if by_distance:
        r = RADIUS_KM[transport]
        radius = st.slider(f"최대 직선거리 ({TRANSPORT_NAMES[transport]}, km)", r["min"], r["max"],
                           r["default"], r["step"], format="%.1f km", key=f"custom_radius_{transport}")
    current = custom_conditions(oid, transport, visit, c, radius)
    if st.button("추천 받기", type="primary", width="stretch", key="custom_submit"):
        if oid is None:
            st.warning("출발지를 골라 주세요.")
        else:
            ss.custom_result = {"origin": oid, "visit": visit, "c": c, "transport": transport,
                                "radius": radius, "conditions": current}
    res = ss.get("custom_result")
    if not res:
        safety_notice()
        return
    if res.get("conditions") != current:
        # 입력값은 그대로 두고, 이전 조건으로 계산한 결과는 숨긴다.
        st.info(CONDITIONS_CHANGED, icon="🔄")
        safety_notice()
        return
    origin = ORIGINS[res["origin"]]
    if res["transport"] in DISTANCE_MODES:
        render_distance_results(origin, res)
        safety_notice()
        return
    ranked = rank(origin, PLACES, res["c"])[:6]
    example_banner()
    refresh_box("custom")
    mode = "버스" if res["transport"] == "bus" else "자동차"
    st.markdown(f"#### {origin['name']} 출발 · {mode} · 추천 {len(ranked)}곳")
    if res["transport"] == "bus":
        st.markdown(f"<p class='fact' data-testid='origin-stop'>🚏 {stop_line('출발지', origin, bus_stops()[0])}</p>",
                    unsafe_allow_html=True)
        st.caption(STOP_GUIDE)
    if not ranked:
        st.warning("조건에 맞는 후보가 없어요. 이동 시간이나 필수 조건을 바꿔 보세요.")
    for i, (p, m) in enumerate(ranked, 1):
        render_card(f"{i}.", origin, p, m, res["visit"], transport=res["transport"])
    safety_notice()


def render_distance_results(origin: dict, res: dict):
    mode, radius = res["transport"], res["radius"]
    ranked, no_coords = rank_by_distance(origin, PLACES, res["c"], radius)
    example_banner()
    refresh_box("custom", by_distance=True)
    st.markdown(f"#### {origin['name']} 출발 · {TRANSPORT_NAMES[mode]} · 직선 {radius:g}km 이내 {len(ranked)}곳")
    if no_coords:
        st.caption(f"좌표가 없는 후보 {no_coords}곳은 제외했어요.")
    if mode == "bicycle" and ranked:
        st.warning(BIKE_WEB_NOTICE, icon="📱")
    if not ranked:
        st.warning(f"직선 {radius:g}km 안에 조건에 맞는 후보가 없어요. "
                   "위에서 ‘최대 직선거리’를 늘리거나 필수 조건(예산·편의시설·반려동물)을 줄인 뒤 다시 추천 받아 보세요.")
    for i, (p, km) in enumerate(ranked, 1):
        render_card(f"{i}.", origin, p, None, res["visit"], transport=mode, km=km)


def change_activity():
    ss.pop("activity_result", None)


def page_activity():
    back_home()
    st.subheader("활동 추천")
    oid = origin_select("activity")
    act = st.selectbox("하고 싶은 활동", list(ACTIVITY_LABELS), format_func=ACTIVITY_LABELS.get,
                       key="activity_act")
    only = st.toggle("선택한 활동만 추천", key="activity_only")
    visit = st.date_input("방문일", value=date.today(), key="activity_visit")
    c = constraint_inputs("activity")
    if st.button("추천 받기", type="primary", width="stretch", key="activity_submit"):
        if oid is None:
            st.warning("출발지를 골라 주세요.")
        else:
            ss.activity_result = {"origin": oid, "act": act, "only": only, "visit": visit, "c": c}
    res = ss.get("activity_result")
    if not res:
        safety_notice()
        return
    origin = ORIGINS[res["origin"]]
    matched, others = split_by_activity(origin, PLACES, res["c"], res["act"], res["only"])
    label = ACTIVITY_LABELS[res["act"]]
    example_banner()
    refresh_box("activity")
    st.markdown(f"#### 선택한 활동({label})에 맞는 곳 {len(matched)}곳")
    if not matched:
        st.warning(f"{origin['name']}에서 조건 안에 갈 수 있는 ‘{label}’ 후보가 없어요.")
        st.button("활동 바꾸기", type="primary", key="activity_change", on_click=change_activity)
    for i, (p, m) in enumerate(matched, 1):
        render_card(f"{i}.", origin, p, m, res["visit"])
    if res["only"]:
        st.caption("‘선택한 활동만 추천’이 켜져 있어 다른 활동 후보는 숨겼어요.")
    elif others:
        with st.expander(f"다른 활동도 보기 ({len(others)}곳)"):
            st.caption("선택한 활동과 다른 후보예요. 위 목록과 별도로 정렬했고, 같은 필수 조건을 적용했어요.")
            for p, m in others[:6]:
                render_card("·", origin, p, m, res["visit"])
    safety_notice()


{"home": page_home, "basic": page_basic, "custom": page_custom,
 "activity": page_activity}[ss.page]()
