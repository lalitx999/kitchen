"""
ค่าส่งจากระยะทางถนน (Google Routes API) — mock requests ทั้งหมด ไม่เรียกเน็ตจริง
เคสจริง TM261122-5UD6: เส้นตรง 9.61 กม. (ค่าส่ง 72 / ไรเดอร์ 60) แต่ขี่จริง ~13 กม. (ควรเป็น 90 / 75)
"""
from decimal import Decimal

import pytest
import requests
from django.core.cache import cache
from django.urls import reverse

from apps.orders.models import Order
from apps.orders.services import pricing_service, route_distance_service

from .conftest import SHOP_LAT, SHOP_LNG, checkout_payload
from .test_orders import _fill_cart

pytestmark = [pytest.mark.real_routes, pytest.mark.django_db]


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError('not json')
        return self._payload


@pytest.fixture(autouse=True)
def routes_setup(settings):
    settings.GOOGLE_ROUTES_API_KEY = 'test-routes-key'
    settings.GOOGLE_ROUTES_TRAVEL_MODE = 'TWO_WHEELER'
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def google(monkeypatch):
    """แทน requests.post · ตั้ง google.response / google.error ได้ · google.calls เก็บทุกครั้งที่ถูกเรียก"""
    class Google:
        response = FakeResponse(payload={'routes': [{'distanceMeters': 13000}]})
        error = None
        calls: list = []  # noqa: RUF012 (ล้างใหม่ทุก test ด้านล่าง)

    def fake_post(url, json=None, headers=None, timeout=None):
        Google.calls.append({'url': url, 'json': json, 'headers': headers, 'timeout': timeout})
        if Google.error:
            raise Google.error
        return Google.response

    Google.calls = []
    monkeypatch.setattr(route_distance_service.requests, 'post', fake_post)
    return Google


def _pin():
    return pricing_service.make_point(SHOP_LAT + 0.05, SHOP_LNG + 0.05)


# --------------------------------------------------------------------------- สำเร็จ
def test_quote_uses_road_distance_13km(branch, google):
    quote = pricing_service.quote_delivery(branch, _pin())
    assert quote.distance_km == Decimal('13.00')
    assert (quote.fee, quote.rider_fee) == (Decimal('90.00'), Decimal('75.00'))

    call = google.calls[0]
    assert call['url'] == route_distance_service.ROUTES_URL
    assert call['headers'] == {'X-Goog-Api-Key': 'test-routes-key', 'X-Goog-FieldMask': 'routes.distanceMeters'}
    assert call['json']['travelMode'] == 'TWO_WHEELER'
    assert call['json']['origin'] == {'location': {'latLng': {'latitude': SHOP_LAT, 'longitude': SHOP_LNG}}}
    assert call['timeout'], 'ต้องมี timeout เสมอ'


def test_order_uses_same_road_distance_as_quote(customer_client, customer, menu, google):
    _fill_cart(customer_client, menu)
    lat, lng = SHOP_LAT + 0.05, SHOP_LNG + 0.05
    quote_page = customer_client.post(reverse('orders:checkout_quote'), {'latitude': lat, 'longitude': lng})
    assert '฿90' in quote_page.content.decode()

    customer_client.post(reverse('orders:checkout'), checkout_payload(lat=lat, lng=lng))
    order = Order.objects.get(customer=customer)
    assert (order.distance_km, order.delivery_fee, order.rider_fee) == (
        Decimal('13.00'), Decimal('90.00'), Decimal('75.00'))
    assert len(google.calls) == 1, 'ตอนกดสั่งต้องใช้ผลจาก cache ของตอนปักหมุด'


def test_zero_distance_when_field_missing(branch, google):
    google.response = FakeResponse(payload={'routes': [{}]})  # Google ไม่ส่งฟิลด์ที่เป็น 0
    assert pricing_service.quote_delivery(branch, _pin()).distance_km == Decimal('0.00')


def test_drive_mode_setting(branch, google, settings):
    settings.GOOGLE_ROUTES_TRAVEL_MODE = 'drive'
    pricing_service.quote_delivery(branch, _pin())
    assert google.calls[0]['json']['travelMode'] == 'DRIVE'


# --------------------------------------------------------------------------- cache
def test_cache_hit_does_not_call_again(branch, google):
    pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.05, SHOP_LNG + 0.05))
    # ลากหมุดไปไม่ถึง 5 เมตร -> ปัด 4 ตำแหน่งแล้วได้ key เดิม
    pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.050004, SHOP_LNG + 0.049996))
    assert len(google.calls) == 1


def test_different_pin_calls_again(branch, google):
    pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.05, SHOP_LNG + 0.05))
    pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.06, SHOP_LNG + 0.05))
    assert len(google.calls) == 2


def test_failure_is_not_cached(branch, google):
    google.error = requests.Timeout()
    with pytest.raises(pricing_service.InvalidLocation):
        pricing_service.quote_delivery(branch, _pin())
    google.error = None
    assert pricing_service.quote_delivery(branch, _pin()).distance_km == Decimal('13.00')
    assert len(google.calls) == 2


def test_user_lookup_limit(branch, google, monkeypatch):
    monkeypatch.setattr(route_distance_service, 'USER_LOOKUP_LIMIT', 2)
    for i in range(2):
        pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.01 * (i + 1), SHOP_LNG),
                                       requester_id=7)
    with pytest.raises(pricing_service.InvalidLocation, match='บ่อยเกินไป'):
        pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.05, SHOP_LNG), requester_id=7)
    # หมุดที่เคยถามแล้วยังได้คำตอบจาก cache ไม่นับโควตา
    pricing_service.quote_delivery(branch, pricing_service.make_point(SHOP_LAT + 0.01, SHOP_LNG), requester_id=7)
    assert len(google.calls) == 2


# --------------------------------------------------------------------------- ล้มเหลว = ไม่มีระยะสำรอง
FAILURES = {
    'timeout': {'error': requests.Timeout()},
    'connection': {'error': requests.ConnectionError()},
    'http_403': {'response': FakeResponse(403, {'error': {'code': 403, 'status': 'PERMISSION_DENIED'}})},
    'http_500': {'response': FakeResponse(500, None, 'oops')},
    'not_json': {'response': FakeResponse(200, None)},
    'no_route': {'response': FakeResponse(200, {})},
    'empty_routes': {'response': FakeResponse(200, {'routes': []})},
}


@pytest.mark.parametrize('case', FAILURES.values(), ids=FAILURES.keys())
def test_api_failure_raises(branch, google, case):
    google.error = case.get('error')
    if 'response' in case:
        google.response = case['response']
    with pytest.raises(pricing_service.InvalidLocation, match='คำนวณระยะทางไม่ได้'):
        pricing_service.quote_delivery(branch, _pin())


def test_missing_key_raises_without_calling(branch, google, settings):
    settings.GOOGLE_ROUTES_API_KEY = ''
    with pytest.raises(pricing_service.InvalidLocation, match='คำนวณระยะทางไม่ได้'):
        pricing_service.quote_delivery(branch, _pin())
    assert google.calls == []


@pytest.mark.parametrize('case', ['timeout', 'no_route', 'missing_key'])
def test_failure_blocks_order(customer_client, menu, google, settings, case):
    _fill_cart(customer_client, menu)
    if case == 'timeout':
        google.error = requests.Timeout()
    elif case == 'no_route':
        google.response = FakeResponse(200, {})
    else:
        settings.GOOGLE_ROUTES_API_KEY = ''
    quote_page = customer_client.post(reverse('orders:checkout_quote'),
                                      {'latitude': SHOP_LAT + 0.05, 'longitude': SHOP_LNG})
    assert 'คำนวณระยะทางไม่ได้ ลองใหม่' in quote_page.content.decode()

    response = customer_client.post(reverse('orders:checkout'), checkout_payload(lat=SHOP_LAT + 0.05))
    assert 'คำนวณระยะทางไม่ได้ ลองใหม่' in response.content.decode()
    assert not Order.objects.exists()


# --------------------------------------------------------------------------- ระยะไกลสุดใช้ กม.ถนน
def test_max_distance_uses_road_km(customer_client, menu, branch, google):
    branch.max_delivery_km = Decimal('10')
    branch.save()
    _fill_cart(customer_client, menu)
    # หมุดห่างเส้นตรง ~5.5 กม. (อยู่ในระยะถ้าคิดเส้นตรง) แต่ถนนจริง 13 กม. -> เกิน 10
    response = customer_client.post(reverse('orders:checkout'), checkout_payload(lat=SHOP_LAT + 0.05))
    assert 'ไกลเกินระยะส่ง (13.00 กม.)' in response.content.decode()
    assert not Order.objects.exists()
