"""추천 로직 (UI와 분리된 순수 함수).

모든 값은 출처(source)와 시점(as_of / fetched_at)을 함께 다룬다.
예시 데이터에는 조회 시각을 붙이지 않는다.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
DATA_PATH = Path(__file__).parent / "data" / "sample_places.json"

ACTIVITY_LABELS = {
    "beach": "해변·바다",
    "forest_trail": "숲·오름 걷기",
    "museum_theme": "박물관·테마공원",
    "water_sports": "수상 레저",
}
AMENITY_LABELS = {"parking": "주차", "restroom": "화장실", "wheelchair": "휠체어 접근"}
FEE_LABELS = {0: "무료(예시)", 1: "유료(예시)"}

# 예시 이동시간 추정 상수: 직선거리 × 우회계수 ÷ 평균속도
DETOUR_FACTOR = 1.35
AVG_SPEED_KMH = 45


# ---------------------------------------------------------------- 데이터
def load_data(path: Path = DATA_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def haversine_km(lat1, lng1, lat2, lng2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def has_coords(p: dict) -> bool:
    return p.get("lat") is not None and p.get("lng") is not None


def stored_car_minutes(origin: dict, place: dict) -> Optional[int]:
    """저장 경로(예시): 장소에 저장된 값이 있으면 사용, 없으면 좌표로 추정."""
    saved = (place.get("stored_car_minutes") or {}).get(origin["id"])
    if saved is not None:
        return int(saved)
    if not (has_coords(origin) and has_coords(place)):
        return None
    km = haversine_km(origin["lat"], origin["lng"], place["lat"], place["lng"])
    return max(5, round(km * DETOUR_FACTOR / AVG_SPEED_KMH * 60))


# ---------------------------------------------------------------- 시점 정보
@dataclass
class LiveValue:
    """외부 조회값. fetched_at은 실제 조회에 성공한 시각(KST)."""
    value: object
    fetched_at: datetime
    source: str


class TTLCache:
    """캐시 재사용 시 원래 조회 시각을 그대로 돌려준다."""

    def __init__(self, ttl: timedelta, now: Callable[[], datetime] = lambda: datetime.now(KST)):
        self.ttl, self.now, self._d = ttl, now, {}

    def get_or_fetch(self, key, fetch: Callable[[], Optional[LiveValue]]) -> Optional[LiveValue]:
        hit = self._d.get(key)
        if hit is not None and self.now() - hit.fetched_at < self.ttl:
            return hit
        fresh = None
        try:
            fresh = fetch()
        except Exception:  # 조회 실패 → 저장 경로 기준으로 안내
            fresh = None
        if fresh is not None:
            self._d[key] = fresh
            return fresh
        self._d.pop(key, None)  # 만료된 값은 현재값으로 쓰지 않는다
        return None


def fmt_kst(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")


# ---------------------------------------------------------------- 필터·순위
@dataclass
class Constraints:
    max_fee_level: Optional[int] = None  # 0 = 무료만
    amenities: list = field(default_factory=list)
    pets: bool = False
    max_car_minutes: int = 45


def meets_constraints(place: dict, c: Constraints) -> bool:
    if c.max_fee_level is not None and place.get("fee_level", 0) > c.max_fee_level:
        return False
    if any(a not in place.get("amenities", []) for a in c.amenities):
        return False
    if c.pets and not place.get("pets"):
        return False
    return True


def demand_drop_pct(origin: dict, place: dict) -> Optional[int]:
    o, p = origin.get("demand_index"), place.get("demand_index")
    if not o or p is None:
        return None
    return round((1 - p / o) * 100)


def score(origin: dict, place: dict, minutes: int) -> float:
    drop = demand_drop_pct(origin, place)
    drop = 0 if drop is None else drop
    return drop - minutes * 0.8


def rank(origin: dict, places: list, c: Constraints) -> list:
    """제약을 통과한 후보를 (place, minutes) 목록으로, 점수 순으로 반환."""
    out = []
    for p in places:
        if p["id"] == origin["id"] or p["name"] == origin["name"]:
            continue
        if not meets_constraints(p, c):
            continue
        m = stored_car_minutes(origin, p)
        if m is None or m > c.max_car_minutes:
            continue
        out.append((p, m))
    out.sort(key=lambda pm: score(origin, pm[0], pm[1]), reverse=True)
    return out


def split_by_activity(origin: dict, places: list, c: Constraints, activity: str,
                      only_selected: bool) -> tuple[list, list]:
    """(일치 후보, 다른 활동 후보). 두 목록은 각각 따로 순위를 매긴다.
    다른 활동 후보에도 같은 필수 조건(c)을 적용한다."""
    ranked = rank(origin, places, c)
    matched = [pm for pm in ranked if activity in pm[0].get("activities", [])]
    others = [] if only_selected else [pm for pm in ranked if activity not in pm[0].get("activities", [])]
    return matched, others


# ---------------------------------------------------------------- 도보·자전거: 직선거리 기준
# 반경(km): 기본값과 사용자가 조절할 수 있는 범위
RADIUS_KM = {
    "walk": {"default": 2.0, "min": 0.5, "max": 10.0, "step": 0.5},
    "bicycle": {"default": 8.0, "min": 1.0, "max": 30.0, "step": 1.0},
}


def straight_km(origin: dict, place: dict) -> Optional[float]:
    if not (has_coords(origin) and has_coords(place)):
        return None
    return haversine_km(origin["lat"], origin["lng"], place["lat"], place["lng"])


def rank_by_distance(origin: dict, places: list, c: Constraints,
                     radius_km: float) -> tuple[list, int]:
    """반경 안 후보를 가까운 순으로 (place, km) 목록으로 반환.
    필수 조건(c)은 적용하고, 자동차 시간 제한은 쓰지 않는다.
    두 번째 값은 좌표가 없어 제외한 후보 수(필수 조건 통과 기준)."""
    out, no_coords = [], 0
    for p in places:
        if p["id"] == origin["id"] or p["name"] == origin["name"]:
            continue
        if not meets_constraints(p, c):
            continue
        km = straight_km(origin, p)
        if km is None:
            no_coords += 1
            continue
        if km <= radius_km:
            out.append((p, km))
    out.sort(key=lambda pk: (pk[1], pk[0]["name"]))
    return out, no_coords


def distance_line(km: float, place: dict) -> str:
    """'출발지에서 직선 약 1.2km · 장소 좌표 기준'. 경로 거리나 소요시간으로 환산하지 않는다."""
    return f"출발지에서 {fmt_straight_distance(km)} · {coord_basis_label(place)}"


# ---------------------------------------------------------------- 길찾기 링크
def _clean(name: str) -> str:
    # 링크 구분자(쉼표·슬래시)가 이름에 섞이지 않게 정리
    return name.replace(",", " ").replace("/", " ").strip()


KAKAO_ROUTE_MODES = {"car", "traffic", "walk", "bicycle"}


def kakao_route_url(mode: str, origin: dict, dest: dict) -> str:
    """카카오맵 길찾기 `/link/by/{이동수단}/이름,위도,경도/이름,위도,경도`.
    좌표가 없으면 장소 검색 링크로 대체한다. 장소명은 URL 인코딩한다."""
    if mode not in KAKAO_ROUTE_MODES:
        raise ValueError(mode)
    if has_coords(origin) and has_coords(dest):
        o = f"{quote(_clean(origin['name']), safe='')},{origin['lat']},{origin['lng']}"
        d = f"{quote(_clean(dest['name']), safe='')},{dest['lat']},{dest['lng']}"
        return f"https://map.kakao.com/link/by/{mode}/{o}/{d}"
    return kakao_to_url(dest) if mode == "car" else kakao_search_url(dest["name"])


def kakao_transit_url(origin: dict, dest: dict) -> str:
    """카카오맵 대중교통 길찾기."""
    return kakao_route_url("traffic", origin, dest)


def kakao_to_url(dest: dict) -> str:
    if has_coords(dest):
        return f"https://map.kakao.com/link/to/{quote(_clean(dest['name']), safe='')},{dest['lat']},{dest['lng']}"
    return kakao_search_url(dest["name"])


def kakao_search_url(name: str) -> str:
    return f"https://map.kakao.com/link/search/{quote('제주 ' + _clean(name), safe='')}"


# ---------------------------------------------------------------- 버스 정류장
BUS_STOPS_PATH = Path(__file__).parent / "data" / "jeju_bus_stops.csv"
BUS_STOPS_META_PATH = Path(__file__).parent / "data" / "jeju_bus_stops_meta.json"
STOP_RADIUS_KM = 1.0


def load_bus_stops(path: Path = BUS_STOPS_PATH,
                   meta_path: Path = BUS_STOPS_META_PATH) -> tuple[Optional[list], Optional[dict]]:
    """추출한 제주 정류장 파일을 읽는다. 실패하거나 비어 있으면 (None, None)."""
    import csv
    try:
        with open(path, encoding="utf-8", newline="") as f:
            stops = []
            for r in csv.DictReader(f):
                try:
                    stops.append({"id": r["stop_id"], "name": r["name"], "lat": float(r["lat"]),
                                  "lng": float(r["lng"]), "collected_on": r["collected_on"]})
                except (KeyError, TypeError, ValueError):
                    continue
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError, KeyError):
        return None, None
    if not stops:
        return None, None
    return stops, meta


def nearest_stop(point: dict, stops: Optional[list],
                 radius_km: float = STOP_RADIUS_KM) -> Optional[tuple[dict, float]]:
    """좌표에서 가장 가까운 정류장과 직선거리(km). 좌표·데이터가 없거나 반경 밖이면 None."""
    if not stops or not has_coords(point):
        return None
    best = min(((s, haversine_km(point["lat"], point["lng"], s["lat"], s["lng"])) for s in stops),
               key=lambda sd: sd[1])
    return best if best[1] <= radius_km else None


def fmt_straight_distance(km: float) -> str:
    """직선거리 표기. 도보 거리·시간으로 환산하지 않는다."""
    m = km * 1000
    return f"직선 약 {round(m / 10) * 10:,}m" if m < 1000 else f"직선 약 {km:.1f}km"


def coord_basis_label(p: dict) -> str:
    # 공식 입구 좌표를 확인한 장소만 'entrance'로 표시한다. 현재 데이터는 모두 근사 좌표.
    return "입구 기준" if p.get("coord_basis") == "entrance" else "장소 좌표 기준"


def stop_line(kind: str, point: dict, stops: Optional[list]) -> str:
    """'관광지 근처 정류장 · [정류장명] · 직선 약 350m (장소 좌표 기준)' 형식의 한 줄."""
    if stops is None:
        return f"{kind} 근처 정류장 정보 없음 (정류장 데이터를 불러오지 못함)"
    hit = nearest_stop(point, stops)
    if hit is None:
        return "가까운 정류장 정보 없음"
    s, km = hit
    return f"{kind} 근처 정류장 · {s['name']} · {fmt_straight_distance(km)} ({coord_basis_label(point)})"


def bus_stop_provenance(meta: Optional[dict]) -> dict:
    if not meta:
        return {"항목": "가까운 정류장", "값": "정보 없음",
                "출처": "정류장 데이터를 불러오지 못함", "시점": "—"}
    return {"항목": "가까운 정류장",
            "값": f"반경 {STOP_RADIUS_KM:g}km 안 가장 가까운 정류장, 직선거리(도보 거리 아님)",
            "출처": (f"{meta['provider']} · {meta['file_name']} ({meta['portal']}, {meta['source_url']}) · "
                    f"{meta['license']} (확인 {meta['license_checked_on']})"),
            "시점": f"정보수집일 {meta['collected_on']}"}


# ---------------------------------------------------------------- 출처·시점 표
def provenance_rows(meta: dict, origin: dict, place: dict, minutes: int,
                    traffic: Optional[LiveValue], forecast: Optional[LiveValue],
                    alert: Optional[LiveValue], visit_day: date) -> list[dict]:
    """카드의 '데이터 출처·시점' 표. 실제 조회값에만 조회 시각을 붙인다."""
    month = meta.get("demand_observed_month")
    drop = demand_drop_pct(origin, place)
    rows = [
        {
            "항목": "과거 방문 수요",
            "값": (f"출발지보다 약 {drop}% 낮음" if drop is not None and drop >= 0
                   else (f"출발지보다 약 {-drop}% 높음" if drop is not None else "비교 불가")),
            "출처": meta.get("demand_source") or "예시 데이터 (직접 작성한 상대 지수)",
            "시점": f"관측월 {month}" if month else "관측월 미확인",
        },
        {
            "항목": "저장 경로(자동차)",
            "값": f"약 {minutes}분",
            "출처": ("예시 데이터: 장소에 저장한 값" if (place.get("stored_car_minutes") or {}).get(origin["id"]) is not None
                    else "예시 추정: 직선거리 × 1.35 ÷ 45km/h"),
            "시점": "기준일 미확인 (실시간 아님)",
        },
        {
            "항목": "현재 교통",
            "값": f"약 {traffic.value}분" if traffic else "미조회 → 저장 경로 기준",
            "출처": traffic.source if traffic else "교통 API 미연결 또는 조회 실패",
            "시점": f"조회 {fmt_kst(traffic.fetched_at)}" if traffic else "—",
        },
        {
            "항목": "방문일 예보",
            "값": str(forecast.value) if forecast else "미조회",
            "출처": forecast.source if forecast else "예보 API 미연결",
            "시점": (f"적용일 {visit_day.isoformat()} · 조회 {fmt_kst(forecast.fetched_at)}" if forecast
                     else f"적용일 {visit_day.isoformat()}"),
        },
        {
            "항목": "현재 기상특보",
            "값": str(alert.value) if alert else "미조회",
            "출처": alert.source if alert else "특보 API 미연결",
            "시점": f"조회 {fmt_kst(alert.fetched_at)}" if alert else "—",
        },
        {
            "항목": "운영·요금",
            "값": FEE_LABELS.get(place.get("fee_level", 0), "미확인"),
            "출처": "예시 데이터",
            "시점": (f"확인일 {place['operating_checked_on']}" if place.get("operating_checked_on")
                     else "확인일 미확인 · 방문 전 확인 필요"),
        },
    ]
    return rows
