"""태양 고도 — 촬영 시각이 밤인지 낮인지(업로드 전 날짜 점검의 밤낮 대조).

NOAA 간이식(오차 ±1° 안팎). 순수 파이썬. 한국 표준시(UTC+9) 기준.
24절기(태양 황경) 계산이 필요해지면 여기에 붙인다.
"""
import math

# 조사지점 좌표가 없거나 시험값일 때 쓰는 기본 위치 — 무등산국립공원 평두메 일대
DEFAULT_LAT, DEFAULT_LON = 35.13, 126.99
KST = 9.0


def valid_latlon(lat, lon) -> bool:
    """한반도 범위의 좌표만 믿는다(0831 DB 의 시험값 123 · 321 같은 값은 버림)"""
    try:
        return 33.0 <= float(lat) <= 39.5 and 124.0 <= float(lon) <= 132.0
    except (TypeError, ValueError):
        return False


def altitude(dt, lat=DEFAULT_LAT, lon=DEFAULT_LON, tz=KST) -> float:
    """현지 시각 dt(naive datetime)의 태양 고도(도). 0 = 지평선, 음수 = 해가 진 뒤"""
    n = dt.timetuple().tm_yday
    hour = dt.hour + dt.minute / 60 + dt.second / 3600
    g = 2 * math.pi / 365 * (n - 1 + (hour - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    dec = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
           - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
           - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    tst = hour * 60 + eqt + 4 * lon - 60 * tz
    ha = math.radians(tst / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(dec) + math.cos(la) * math.cos(dec) * math.cos(ha)
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cz))))
