"""관광지 연락처·예약·상세 정보 (공식 출처로 확인한 값만).

- 예시 관광지 데이터(data/sample_places.json)와 분리해 data/place_details.json에 둔다.
- 이름이 같아도 공식 출처의 기준 좌표가 예시 좌표에서 max_km 이내일 때만 같은 장소로 본다.
  일치가 불확실하면 전화·예약·네이버 상세 링크를 쓰지 않고 네이버 검색 링크만 제공한다.
- 전화번호·예약 URL을 만들어 내지 않는다. 파일이 없거나 깨져도 추천은 그대로 동작한다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from recommender import has_coords, haversine_km

PLACE_DETAILS_PATH = Path(__file__).parent / "data" / "place_details.json"
MATCH_MAX_KM = 1.0
UNKNOWN = "방문 전 확인 필요"
NAVER_PLACE_RE = re.compile(r"^https://map\.naver\.com/p/entry/place/\d+$")
TEL_RE = re.compile(r"^0\d{8,10}$")


def load_place_details(path: Path = PLACE_DETAILS_PATH) -> dict:
    """{place_id: 상세 정보}. 읽기 실패 시 빈 dict."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        places = data.get("places", {})
        return places if isinstance(places, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def verified_details(place: dict, details: dict) -> Optional[dict]:
    """이름과 좌표가 모두 일치할 때만 상세 정보를 돌려준다."""
    d = details.get(place.get("id"))
    if not d or d.get("name") != place.get("name") or not has_coords(place):
        return None
    m = d.get("match") or {}
    try:
        km = haversine_km(place["lat"], place["lng"], float(m["lat"]), float(m["lng"]))
    except (KeyError, TypeError, ValueError):
        return None
    if km > float(m.get("max_km", MATCH_MAX_KM)):
        return None
    return d


def tel_href(d: Optional[dict]) -> Optional[str]:
    tel = ((d or {}).get("phone") or {}).get("tel")
    return f"tel:{tel}" if tel and TEL_RE.match(tel) else None


def reservation_url(d: Optional[dict]) -> Optional[str]:
    r = (d or {}).get("reservation") or {}
    url = r.get("url")
    return url if r.get("bookable") and isinstance(url, str) and url.startswith("https://") else None


def naver_search_url(place: dict) -> str:
    """관광지 이름과 '제주'로 네이버 지도에서 검색."""
    return "https://map.naver.com/p/search/" + quote(f"제주 {place['name']}", safe="")


def naver_place_url(place: dict, d: Optional[dict]) -> str:
    url = (d or {}).get("naver_place_url")
    if isinstance(url, str) and NAVER_PLACE_RE.match(url):
        return url
    return naver_search_url(place)


def detail_rows(d: Optional[dict]) -> list[tuple[str, str]]:
    """상세 정보 펼침의 (항목, 값). 확인되지 않은 항목은 '방문 전 확인 필요'."""
    d = d or {}
    phone = (d.get("phone") or {}).get("display")
    r = d.get("reservation") or {}
    return [
        ("주소", d.get("address") or UNKNOWN),
        ("운영시간", d.get("hours") or UNKNOWN),
        ("휴무일", d.get("closed") or UNKNOWN),
        ("입장료", d.get("fee") or UNKNOWN),
        ("전화번호", phone or UNKNOWN),
        ("예약", r.get("summary") or UNKNOWN),
    ]


def detail_sources(d: Optional[dict]) -> list[dict]:
    return list((d or {}).get("sources") or [])
