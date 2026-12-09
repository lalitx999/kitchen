"""
ระยะทางตามถนนจริงจาก Google Routes API (computeRoutes) ใช้คิดค่าส่ง

ทำไมเรียก API ภายนอกใน request ได้ (ข้อยกเว้นของ CLAUDE.md ข้อ 3) — รายละเอียดใน
docs/modules/module_16_road_distance.md:
- ลูกค้าต้องเห็นค่าส่งทันทีที่ปักหมุด ส่งเข้า Celery แล้วรอผลไม่ได้
- ตั้ง timeout สั้น + เก็บผลใน cache ตามพิกัดที่ปัด 4 ตำแหน่ง (~11 ม.) ตอนกดสั่งจริงจึงไม่เรียกซ้ำ
- จำกัดจำนวนการเรียกใหม่ต่อผู้ใช้ กันคนลากหมุดรัวๆ จนเปลืองโควตา

ถ้าคำนวณไม่ได้ (ไม่มี key, Google error/timeout, หาเส้นทางไม่เจอ) -> RouteDistanceError
ไม่มีระยะสำรอง (เส้นตรง/คูณตัวเลข) เพราะกฎโปรเจกต์ห้ามข้อมูลปลอม
"""
import logging
from decimal import ROUND_HALF_UP, Decimal

import requests
from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.cache import cache

logger = logging.getLogger(__name__)

ROUTES_URL = 'https://routes.googleapis.com/directions/v2:computeRoutes'
# (เชื่อมต่อ, รออ่านผล) วินาที — ลูกค้ารอหน้าเช็กเอาต์อยู่ จึงสั้น
TIMEOUT_SECONDS = (3, 5)
COORD_PLACES = 4                      # ปัดพิกัด ~11 เมตร ลากหมุดนิดเดียวไม่ต้องถาม Google ใหม่
CACHE_SECONDS = 60 * 60 * 24 * 30     # ถนนไม่ค่อยเปลี่ยน เก็บ 30 วัน
ALLOWED_TRAVEL_MODES = {'TWO_WHEELER', 'DRIVE'}
# ต่อผู้ใช้ 1 คน: เรียก Google ใหม่ (ไม่นับที่เจอใน cache) ได้ไม่เกินเท่านี้ ในช่วงเวลานี้
USER_LOOKUP_LIMIT = 20
USER_LOOKUP_WINDOW_SECONDS = 600

TWO_PLACES = Decimal('0.01')
FAILED_MESSAGE = 'คำนวณระยะทางไม่ได้ ลองใหม่'


class RouteDistanceError(Exception):
    """ข้อความแสดงให้ลูกค้าเห็นได้"""


def _travel_mode() -> str:
    mode = (settings.GOOGLE_ROUTES_TRAVEL_MODE or '').upper()
    return mode if mode in ALLOWED_TRAVEL_MODES else 'TWO_WHEELER'


def _rounded(point: Point) -> tuple[float, float]:
    """(lat, lng) ปัดแล้ว — ใช้ทั้งเป็น cache key และส่งให้ Google เพื่อให้ผลใน cache ตรงกับที่ถามจริง"""
    return round(point.y, COORD_PLACES), round(point.x, COORD_PLACES)


def _cache_key(mode: str, origin: tuple, destination: tuple) -> str:
    return f'route:v1:{mode}:{origin[0]:.4f},{origin[1]:.4f}:{destination[0]:.4f},{destination[1]:.4f}'


def _take_user_slot(requester_id) -> None:
    if requester_id is None:
        return
    key = f'route:user:{requester_id}'
    cache.add(key, 0, USER_LOOKUP_WINDOW_SECONDS)
    try:
        used = cache.incr(key)
    except ValueError:  # key หมดอายุพอดีระหว่างสองบรรทัด
        cache.set(key, 1, USER_LOOKUP_WINDOW_SECONDS)
        used = 1
    if used > USER_LOOKUP_LIMIT:
        raise RouteDistanceError('ปักหมุดบ่อยเกินไป รอสักครู่แล้วลองใหม่')


def _waypoint(lat: float, lng: float) -> dict:
    return {'location': {'latLng': {'latitude': lat, 'longitude': lng}}}


def _fetch_meters(api_key: str, mode: str, origin: tuple, destination: tuple) -> int:
    try:
        response = requests.post(
            ROUTES_URL,
            json={'origin': _waypoint(*origin), 'destination': _waypoint(*destination), 'travelMode': mode},
            headers={'X-Goog-Api-Key': api_key, 'X-Goog-FieldMask': 'routes.distanceMeters'},
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        logger.warning('Routes API ติดต่อไม่ได้: %s', exc.__class__.__name__)
        raise RouteDistanceError(FAILED_MESSAGE) from exc

    if response.status_code != 200:
        # ไม่ log body เต็ม (อาจยาว) เอาแค่สถานะ — 403 มักเป็น key ผิด/ไม่ได้เปิด Routes API/IP ไม่ตรง
        logger.warning('Routes API ตอบ %s: %s', response.status_code, response.text[:300])
        raise RouteDistanceError(FAILED_MESSAGE)
    try:
        routes = response.json().get('routes') or []
    except (ValueError, AttributeError) as exc:
        logger.warning('Routes API ตอบไม่ใช่ JSON')
        raise RouteDistanceError(FAILED_MESSAGE) from exc
    if not routes:
        # Google: routes ว่าง = หาเส้นทางไม่ได้ (เช่น หมุดกลางทะเล)
        logger.info('Routes API หาเส้นทางไม่ได้ %s -> %s', origin, destination)
        raise RouteDistanceError(FAILED_MESSAGE)
    # proto3 JSON ไม่ส่งฟิลด์ที่เป็น 0 -> ไม่มี distanceMeters แปลว่า 0 เมตร (หมุดอยู่ที่ร้าน)
    meters = routes[0].get('distanceMeters', 0)
    if not isinstance(meters, int) or meters < 0:
        logger.warning('Routes API distanceMeters ผิดรูป: %r', meters)
        raise RouteDistanceError(FAILED_MESSAGE)
    return meters


def road_distance_km(origin: Point, destination: Point, *, requester_id=None) -> Decimal:
    """ระยะตามถนน (กม. ทศนิยม 2 ตำแหน่ง) จาก origin (ร้าน) ถึง destination (หมุดลูกค้า)"""
    api_key = settings.GOOGLE_ROUTES_API_KEY
    if not api_key:
        logger.error('ยังไม่ได้ตั้ง GOOGLE_ROUTES_API_KEY — คิดค่าส่งไม่ได้')
        raise RouteDistanceError(FAILED_MESSAGE)

    mode = _travel_mode()
    o, d = _rounded(origin), _rounded(destination)
    key = _cache_key(mode, o, d)
    meters = cache.get(key)
    if meters is None:
        _take_user_slot(requester_id)
        meters = _fetch_meters(api_key, mode, o, d)
        cache.set(key, meters, CACHE_SECONDS)  # เก็บเฉพาะผลที่สำเร็จ error ไม่เก็บ ลองใหม่ได้ทันที
    return (Decimal(meters) / 1000).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
