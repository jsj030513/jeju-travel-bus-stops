"""한적한 제주 길잡이 — 개인용 대체 여행지 추천 앱 (Streamlit).

실행: python -m streamlit run app.py
"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import streamlit as st

import html as _html

import live_providers as live
from place_info import (
    PLACE_DETAILS_PATH, detail_rows, detail_sources, load_place_details, naver_place_url,
    reservation_url, tel_href, verified_details,
)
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
.sub-links { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 2px; }
.sub-links a { display: inline-flex; align-items: center; min-height: 44px; padding: 0 12px;
               border: 1px solid rgba(128,128,128,.45); border-radius: 8px; font-size: .9rem;
               text-decoration: none; max-width: 100%; overflow-wrap: anywhere; }
.sub-links a:focus-visible, a.widen:focus-visible { outline: 3px solid #f59e0b; outline-offset: 2px; }
a.widen { display: inline-flex; align-items: center; min-height: 44px; padding: 0 14px;
          border: 1px solid rgba(128,128,128,.45); border-radius: 8px; text-decoration: none; }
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
PAGE_SIZE = 4
MORE_LABEL = "다른 여행지 더 보기"
WIDEN_LABEL = "검색 범위 넓히기"
STOP_GUIDE = "정류장까지의 직선거리입니다. 실제 승하차 정류장과 도보 경로는 카카오맵에서 확인하세요."


@st.cache_resource
def bus_stops():
    # 테스트용으로 경로를 바꿀 수 있다. 읽기에 실패하면 (None, None) → 정류장 안내만 '정보 없음'.
    path = Path(os.environ.get("JEJU_BUS_STOPS_PATH", BUS_STOPS_PATH))
    meta = Path(os.environ.get("JEJU_BUS_STOPS_META_PATH", BUS_STOPS_META_PATH))
    return load_bus_stops(path, meta)

@st.cache_resource
def place_details():
    # 공식 출처로 확인한 상세 정보. 파일이 없거나 깨지면 빈 dict → 네이버 검색 링크만 표시.
    return load_place_details(Path(os.environ.get("JEJU_PLACE_DETAILS_PATH", PLACE_DETAILS_PATH)))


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


# ---------------------------------------------------------------- 4곳씩 더 보기
def new_result_token(page: str) -> str:
    """새 추천 결과마다 고유 토큰. 이전 결과의 표시 개수는 지워 4곳부터 다시 보여준다."""
    for k in [k for k in ss.keys() if k.startswith(f"shown::{page}:")]:
        del ss[k]
    ss["_result_seq"] = ss.get("_result_seq", 0) + 1
    return f"{page}:{ss['_result_seq']}"


def _show_more(key: str, total: int):
    ss[key] = min(total, ss.get(key, PAGE_SIZE) + PAGE_SIZE)


def show_paged(items: list, list_key: str, render, widen=None):
    """items를 4곳씩 보여주고, 남은 후보가 있으면 '다른 여행지 더 보기'를 둔다.
    남은 후보가 없으면 더 보기를 숨기고 widen()으로 검색 범위 넓히기를 안내한다."""
    ids = [it[0]["id"] for it in items]
    assert len(ids) == len(set(ids)), "중복 후보"
    key = f"shown::{list_key}"
    shown = min(len(items), ss.get(key, PAGE_SIZE))
    for i, it in enumerate(items[:shown]):
        render(i, it)
    remaining = len(items) - shown
    if remaining > 0:
        st.button(f"{MORE_LABEL} ({min(PAGE_SIZE, remaining)}곳 / 남은 {remaining}곳)", width="stretch",
                  key=f"more::{list_key}", on_click=_show_more, args=(key, len(items)))
    elif widen:
        widen()


def widen_anchor(anchor: str, note: str):
    """입력값은 바꾸지 않고, 사용자가 범위를 직접 조절하도록 입력 위치로 이동시킨다."""
    st.markdown(f"<p class='muted'>{note}</p><a class='widen' href='#{anchor}'>🔎 {WIDEN_LABEL}</a>",
                unsafe_allow_html=True)


def anchor(name: str):
    st.markdown(f"<div id='{name}'></div>", unsafe_allow_html=True)


def go_custom_with_origin(oid):
    # 기본 추천은 범위가 고정이라 맞춤 추천으로 연결한다. 출발지만 채우고 다른 조건은 바꾸지 않는다.
    ss.pop("custom_result", None)
    if oid:
        ss["custom_origin"] = oid
    ss.page = "custom"


GPS_RADIUS_KM = 15  # 기본 검색 반경
GPS_RADIUS_RANGE = {"min": 1, "max": 60, "step": 1}
GPS_RADIUS_CHANGED = "검색 반경을 바꿨어요. ‘이 반경으로 다시 검색’을 누르면 같은 위치에서 다시 찾아요."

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


def sub_links(place: dict, details: Optional[dict]):
    """길찾기 아래 보조 링크. 확인된 전화·예약만 표시하고, 네이버는 상세 또는 검색 링크."""
    links = []
    tel = tel_href(details)
    if tel:
        links.append(f"<a href='{tel}'>📞 전화하기</a>")
    resv = reservation_url(details)
    if resv:
        links.append(f"<a href='{_html.escape(resv)}' target='_blank' rel='noopener noreferrer'>📅 예약하기</a>")
    links.append(f"<a href='{_html.escape(naver_place_url(place, details))}' target='_blank' "
                 f"rel='noopener noreferrer'>네이버에서 장소 정보 보기</a>")
    # st.markdown은 모든 링크에 새 탭(target)을 붙이므로, tel: 링크가 빈 탭을 열지 않게 st.html로 그린다.
    st.html(f"<div class='sub-links'>{''.join(links)}</div>")


def render_details(place: dict, details: Optional[dict]):
    rows = detail_rows(details)
    st.markdown("\n".join(f"- **{k}**: {_html.escape(v)}" for k, v in rows), unsafe_allow_html=True)
    if details:
        src = " · ".join(f"<a href='{_html.escape(s['url'])}' target='_blank' rel='noopener noreferrer'>"
                         f"{_html.escape(s['label'])}</a> (확인 {s['checked_on']})" for s in detail_sources(details))
        home = details.get("homepage")
        st.markdown(f"<p class='muted'>출처: {src}"
                    + (f" · <a href='{_html.escape(home)}' target='_blank' rel='noopener noreferrer'>홈페이지</a>"
                       if home else "") + "</p>", unsafe_allow_html=True)
    else:
        st.markdown("<p class='muted'>공식 출처에서 확인한 정보가 아직 없어요. "
                    "‘네이버에서 장소 정보 보기’나 현장 안내로 확인하세요.</p>", unsafe_allow_html=True)


def render_card(label: str, origin: dict, place: dict, minutes: Optional[int], visit_day: date,
                transport: str = "car", km: Optional[float] = None):
    by_distance = km is not None
    traffic, forecast, alert = live_values(origin, place, visit_day, with_traffic=not by_distance)
    with st.container(border=True):
        tags = " · ".join(ACTIVITY_LABELS[a] for a in place.get("activities", []))
        st.markdown(f"**{label} {place['name']}**  \n<span class='muted'>{tags}</span>",
                    unsafe_allow_html=True)

        facts = []
        details = verified_details(place, place_details())
        if by_distance:
            # 직선거리 바로 아래에 길찾기 버튼. 경로 거리·소요시간으로 환산하지 않는다.
            st.markdown(f"<p class='fact'>📏 {distance_line(km, place)}</p>", unsafe_allow_html=True)
            st.link_button(ROUTE_BUTTON.get(transport, "🧭 카카오맵 길찾기"),
                           kakao_route_url(transport, origin, place),
                           type="primary", width="stretch")
            sub_links(place, details)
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
        if details:
            facts.append("🕘 운영·요금: 상세 정보 참고 <span class='muted'>(공식 홈페이지 확인)</span>")
        else:
            facts.append("🕘 운영·요금: " + (f"확인일 {checked}" if checked else "방문 전 확인 필요") +
                         " <span class='muted'>(예시 데이터)</span>")
        st.markdown("".join(f"<p class='fact'>{f}</p>" for f in facts), unsafe_allow_html=True)

        if transport == "bus":
            st.link_button("🚌 버스·대중교통 길찾기", kakao_transit_url(origin, place),
                           type="primary", width="stretch")
            sub_links(place, details)
        elif not by_distance:
            st.link_button("🧭 카카오맵 길찾기", kakao_route_url("car", origin, place), type="primary", width="stretch")
            sub_links(place, details)

        with st.expander("상세 정보"):
            render_details(place, details)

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
            ss.basic_result = {"gps": point, "visit": visit, "radius": GPS_RADIUS_KM,
                               "token": new_result_token("basic")}
            ss.basic_gps_radius = GPS_RADIUS_KM  # 새 위치를 받으면 반경 입력도 기본값으로
        else:
            ss.pop("basic_result", None)
            st.info("위치를 가져오지 못했어요. 다시 시도하거나 목록에서 출발지를 골라 주세요.")
    if ok:
        if oid is None:
            st.warning("출발지를 골라 주세요.")
        else:
            ss.basic_result = {"origin": oid, "visit": visit, "token": new_result_token("basic")}
    res = ss.get("basic_result")
    if not res:
        safety_notice()
        return
    if "gps" in res:
        render_gps_results(res)
        safety_notice()
        return
    origin = ORIGINS[res["origin"]]
    ranked = rank(origin, PLACES, Constraints(max_car_minutes=45))
    example_banner()
    refresh_box("basic")
    st.markdown(f"#### {origin['name']} 근처 대체 여행지 {len(ranked)}곳")
    st.caption(f"자동차 45분 안의 후보를 추천 순으로 {PAGE_SIZE}곳씩 보여줘요.")
    if not ranked:
        st.warning("45분 안에 갈 수 있는 후보가 없어요.")
    show_paged(ranked, f"{res['token']}:list",
               lambda i, it: render_card(f"{i + 1}.", origin, it[0], it[1], res["visit"]),
               widen=lambda: basic_widen(res["origin"], "자동차 45분 안의 후보를 모두 보여줬어요."))
    safety_notice()


def apply_gps_radius():
    """이미 받아 둔 GPS 좌표로 새 반경을 적용한다. 위치 권한을 다시 요청하지 않는다."""
    res = ss.get("basic_result")
    if res and "gps" in res:
        ss.basic_result = {**res, "radius": ss.basic_gps_radius, "token": new_result_token("basic")}


def render_gps_results(res: dict):
    origin, radius = res["gps"], res.get("radius", GPS_RADIUS_KM)
    ss.setdefault("basic_gps_radius", radius)
    example_banner()
    # 같은 화면에서 반경을 바꿔 다시 검색한다. '검색 범위 넓히기'는 이 입력으로 이동한다.
    anchor("gps-range")
    with st.container(border=True):
        r = GPS_RADIUS_RANGE
        picked = st.slider("내 위치 검색 반경 (직선, km)", r["min"], r["max"], step=r["step"],
                           format="%d km", key="basic_gps_radius")
        st.button("이 반경으로 다시 검색", width="stretch", key="basic_gps_apply", on_click=apply_gps_radius,
                  type="primary" if picked != radius else "secondary")
        st.caption("받아 둔 위치를 다시 쓰므로 위치 권한을 다시 묻지 않아요. 반경은 직접 바꿀 때만 달라져요.")
    if picked != radius:
        st.info(GPS_RADIUS_CHANGED, icon="🔄")
        return
    nearby, _ = rank_by_distance(origin, PLACES, Constraints(), radius)
    st.markdown(f"#### 내 위치에서 직선 {radius:g}km 이내 여행지 {len(nearby)}곳")
    st.caption(f"가까운 순으로 {PAGE_SIZE}곳씩 보여줘요.")
    if not nearby:
        st.info(f"직선 {radius:g}km 안에 등록된 여행지가 없어요. 위에서 검색 반경을 늘려 다시 검색하거나 "
                "목록에서 출발지를 고를 수 있어요.")
    show_paged(nearby, f"{res['token']}:gps",
               lambda i, it: render_card(f"{i + 1}.", origin, it[0], None, res["visit"], km=it[1]),
               widen=lambda: widen_anchor("gps-range", f"내 위치 기준 직선 {radius:g}km 안의 후보를 모두 보여줬어요. "
                                          "더 먼 곳을 보려면 위에서 검색 반경을 직접 늘린 뒤 다시 검색하세요."))


def basic_widen(oid, note: str):
    st.markdown(f"<p class='muted'>{note} 더 먼 곳은 맞춤 추천에서 최대 거리·시간을 직접 정해 찾을 수 있어요.</p>",
                unsafe_allow_html=True)
    st.button(f"🔎 {WIDEN_LABEL}", key="basic_widen", on_click=go_custom_with_origin, args=(oid,))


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
    anchor("custom-range")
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
                                "radius": radius, "conditions": current, "token": new_result_token("custom")}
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
    ranked = rank(origin, PLACES, res["c"])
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
    show_paged(ranked, f"{res['token']}:main",
               lambda i, it: render_card(f"{i + 1}.", origin, it[0], it[1], res["visit"], transport=res["transport"]),
               widen=lambda: widen_anchor("custom-range", f"자동차 {res['c'].max_car_minutes}분 안의 후보를 모두 보여줬어요. "
                                          "더 먼 곳을 보려면 최대 이동 시간이나 필수 조건을 직접 바꾼 뒤 다시 추천 받으세요."))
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
    show_paged(ranked, f"{res['token']}:main",
               lambda i, it: render_card(f"{i + 1}.", origin, it[0], None, res["visit"], transport=mode, km=it[1]),
               widen=lambda: widen_anchor("custom-range", f"직선 {radius:g}km 안의 후보를 모두 보여줬어요. "
                                          "더 먼 곳을 보려면 최대 직선거리나 필수 조건을 직접 바꾼 뒤 다시 추천 받으세요."))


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
    anchor("activity-range")
    c = constraint_inputs("activity")
    if st.button("추천 받기", type="primary", width="stretch", key="activity_submit"):
        if oid is None:
            st.warning("출발지를 골라 주세요.")
        else:
            ss.activity_result = {"origin": oid, "act": act, "only": only, "visit": visit, "c": c,
                                  "token": new_result_token("activity")}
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
    show_paged(matched, f"{res['token']}:matched",
               lambda i, it: render_card(f"{i + 1}.", origin, it[0], it[1], res["visit"]),
               widen=(lambda: widen_anchor("activity-range", f"자동차 {res['c'].max_car_minutes}분 안의 ‘{label}’ 후보를 모두 보여줬어요. "
                                           "더 먼 곳을 보려면 최대 이동 시간이나 필수 조건을 직접 바꾼 뒤 다시 추천 받으세요."))
               if matched else None)
    if res["only"]:
        st.caption("‘선택한 활동만 추천’이 켜져 있어 다른 활동 후보는 숨겼어요.")
    elif others:
        with st.expander(f"다른 활동도 보기 ({len(others)}곳)"):
            st.caption("선택한 활동과 다른 후보예요. 위 목록과 별도로 정렬했고, 같은 필수 조건을 적용했어요.")
            show_paged(others, f"{res['token']}:others",
                       lambda i, it: render_card("·", origin, it[0], it[1], res["visit"]))
    safety_notice()


{"home": page_home, "basic": page_basic, "custom": page_custom,
 "activity": page_activity}[ss.page]()
