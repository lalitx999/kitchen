"""ตั้งค่าที่ทุก test ใช้ร่วมกัน"""
import pytest


@pytest.fixture(autouse=True)
def _isolated_media(settings, tmp_path):
    # ไฟล์ที่ test อัปโหลด (รูปเมนู, สลิป) ลงโฟลเดอร์ชั่วคราว ไม่ปนกับไฟล์จริงของเครื่อง
    settings.MEDIA_ROOT = tmp_path / 'media'
    settings.PRIVATE_MEDIA_ROOT = tmp_path / 'private_media'


def _straight_line_km_for_tests(origin, destination, *, requester_id=None):
    """ตัวแทน Google Routes ใน test อื่นๆ (ห้ามเรียกเน็ตจริงใน test) — ใช้เส้นตรงให้ตัวเลขเดิมของ test ยังใช้ได้"""
    import math
    from decimal import ROUND_HALF_UP, Decimal

    lat1, lng1, lat2, lng2 = map(math.radians, (origin.y, origin.x, destination.y, destination.x))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    km = 2 * 6371.0088 * math.asin(math.sqrt(a))
    return Decimal(str(km)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


@pytest.fixture(autouse=True)
def _fake_road_distance(request, monkeypatch):
    if request.node.get_closest_marker('real_routes'):
        return
    from apps.orders.services import route_distance_service
    monkeypatch.setattr(route_distance_service, 'road_distance_km', _straight_line_km_for_tests)
