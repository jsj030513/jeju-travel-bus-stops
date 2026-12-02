"""실시간 조회 공급자 자리.

이 버전은 외부 API에 연결하지 않는다. 각 함수는 None을 돌려주며,
화면은 None을 '미조회'로 표시하고 저장 경로·예시 데이터 기준으로 동작한다.
실제 API를 붙일 때는 이용 조건과 키를 확인한 뒤, 조회에 성공한 경우에만
LiveValue(value, fetched_at=조회 시각, source=출처)를 돌려주도록 구현한다.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from recommender import LiveValue


def fetch_traffic_minutes(origin: dict, place: dict) -> Optional[LiveValue]:
    return None  # 교통 API 미연결


def fetch_forecast(place: dict, visit_day: date) -> Optional[LiveValue]:
    return None  # 예보 API 미연결


def fetch_weather_alert() -> Optional[LiveValue]:
    return None  # 특보 API 미연결


def connected() -> dict:
    return {"traffic": False, "forecast": False, "alert": False}
