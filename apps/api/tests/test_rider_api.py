"""
API แอปไรเดอร์ (/api/v1/rider/): ล็อกอินด้วย token, สิทธิ์, ครบเส้นทางรับงาน -> ส่งสำเร็จ, พิกัด, push
ใช้ fixture และ helper เดียวกับ test ของหน้าเว็บไรเดอร์ เพื่อยืนยันว่า API เดินผ่าน service ชุดเดียวกัน
"""
import pytest
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.delivery.models import DeliveryProof, RiderProfile
from apps.delivery.services import live_location_service, rider_service
from apps.delivery.tests.test_jobs import _clear_cache, paid_order, photo  # noqa: F401 - fixtures
from apps.notifications.models import DeviceToken
from apps.notifications.services import notify_service
from apps.orders.models import OrderStatus
from apps.orders.services import order_service
from apps.orders.tests.conftest import (  # noqa: F401 - fixtures
    SHOP_LAT,
    SHOP_LNG,
    branch,
    customer,
    customer_client,
    menu,
    owner_client,
)

PASSWORD = 'rider-pass-1234'


def url(name, *args):
    return reverse(f'rider_api:{name}', args=args)


def make_api_rider(email='rider@example.test', online=True):
    user = User.objects.create_user(email=email, password=PASSWORD, full_name='น้องไรเดอร์', phone='0899999999', role=Role.RIDER)
    profile = rider_service.create_rider_profile(user, vehicle_plate='1กข1234')
    if online:
        rider_service.set_online(profile, online=True)
    client = APIClient()
    token = Token.objects.create(user=user)
    client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
    client.user = user
    return client


@pytest.fixture
def api_rider(db):
    return make_api_rider()


# --------------------------------------------------------------------------- ล็อกอิน
@pytest.mark.django_db
def test_login_returns_token_and_replaces_old_one():
    make_api_rider()
    client = APIClient()
    first = client.post(url('login'), {'email': 'rider@example.test', 'password': PASSWORD}, format='json')
    assert first.status_code == 200
    assert first.json()['rider']['vehicle_plate'] == '1กข1234'
    second = client.post(url('login'), {'email': 'RIDER@example.test', 'password': PASSWORD}, format='json')
    assert second.status_code == 200
    assert Token.objects.filter(user__email='rider@example.test').count() == 1   # ใช้ได้ทีละเครื่อง
    old = APIClient()
    old.credentials(HTTP_AUTHORIZATION=f'Token {first.json()["token"]}')
    assert old.get(url('me')).status_code == 401


@pytest.mark.django_db
def test_login_wrong_password_and_non_rider(customer):
    client = APIClient()
    make_api_rider()
    assert client.post(url('login'), {'email': 'rider@example.test', 'password': 'nope'}, format='json').status_code == 400
    customer.set_password(PASSWORD)
    customer.save()
    response = client.post(url('login'), {'email': customer.email, 'password': PASSWORD}, format='json')
    assert response.status_code == 403
    assert not Token.objects.filter(user=customer).exists()


@pytest.mark.django_db
def test_login_locks_after_repeated_failures(settings):
    settings.LOGIN_MAX_FAILURES = 2
    make_api_rider()
    client = APIClient()
    for _ in range(2):
        client.post(url('login'), {'email': 'rider@example.test', 'password': 'nope'}, format='json')
    response = client.post(url('login'), {'email': 'rider@example.test', 'password': PASSWORD}, format='json')
    assert response.status_code == 429


@pytest.mark.django_db
def test_requires_token_and_rider_role(customer):
    assert APIClient().get(url('home')).status_code == 401
    token = Token.objects.create(user=customer)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
    assert client.get(url('home')).status_code == 403


@pytest.mark.django_db
def test_deactivated_rider_token_stops_working(api_rider):
    User.objects.filter(pk=api_rider.user.pk).update(is_active=False)
    assert api_rider.get(url('me')).status_code == 401


@pytest.mark.django_db
def test_web_session_cannot_call_api(api_rider):
    from django.test import Client

    web = Client()
    web.force_login(api_rider.user)
    assert web.get(url('me')).status_code == 401   # API รับเฉพาะ token


@pytest.mark.django_db
def test_logout_deletes_token_and_goes_offline(api_rider):
    DeviceToken.objects.create(user=api_rider.user, token='fcm-1')
    assert api_rider.post(url('logout'), {'device_token': 'fcm-1'}, format='json').status_code == 204
    assert not Token.objects.filter(user=api_rider.user).exists()
    assert not RiderProfile.objects.get(user=api_rider.user).is_online
    assert not DeviceToken.objects.get(token='fcm-1').is_active


# --------------------------------------------------------------------------- หน้าแรก / สถานะ
@pytest.mark.django_db
def test_home_shows_new_jobs_only_when_online(api_rider, customer_client, customer, menu):
    order = paid_order(customer_client, customer, menu)
    body = api_rider.get(url('home')).json()
    assert [j['id'] for j in body['available_jobs']] == [str(order.pk)]
    job = body['available_jobs'][0]
    assert job['can_accept'] and 'recipient_phone' not in job   # ยังไม่รับงาน ไม่เห็นเบอร์ลูกค้า
    assert body['today']['jobs'] == 0

    offline = make_api_rider('off@example.test', online=False)
    assert offline.get(url('home')).json()['available_jobs'] == []


@pytest.mark.django_db
def test_home_query_count_does_not_grow_with_jobs(api_rider, customer_client, customer, menu,
                                                   django_assert_num_queries):
    """แอปเรียก home/ ทุก 5 วิ: จำนวน query ต้องคงที่ ไม่เพิ่มตามจำนวนงาน (กัน N+1)
    7 = token+user, โปรไฟล์, งานของฉัน + รายการอาหาร, สรุปวันนี้, งานใหม่ + รายการอาหาร"""
    orders = [paid_order(customer_client, customer, menu) for _ in range(3)]
    api_rider.post(url('job_accept', orders[0].pk))
    with django_assert_num_queries(7):
        body = api_rider.get(url('home')).json()
    assert (len(body['my_jobs']), len(body['available_jobs'])) == (1, 2)

    for order in orders[1:]:
        api_rider.post(url('job_accept', order.pk))
    for _ in range(3):
        paid_order(customer_client, customer, menu)
    with django_assert_num_queries(7):
        body = api_rider.get(url('home')).json()
    assert (len(body['my_jobs']), len(body['available_jobs'])) == (3, 3)


@pytest.mark.django_db
def test_status_toggle_and_cannot_go_offline_with_active_job(api_rider, customer_client, customer, menu):
    order = paid_order(customer_client, customer, menu)
    assert api_rider.post(url('status'), {'online': 'yes'}, format='json').status_code == 400
    api_rider.post(url('job_accept', order.pk))
    assert api_rider.post(url('status'), {'online': False}, format='json').status_code == 409
    api_rider.post(url('job_release', order.pk))
    response = api_rider.post(url('status'), {'online': False}, format='json')
    assert response.status_code == 200 and response.json()['is_online'] is False


# --------------------------------------------------------------------------- เส้นทางงาน
@pytest.mark.django_db
def test_full_flow_accept_arrive_pickup_complete(api_rider, customer_client, customer, menu):
    order = paid_order(customer_client, customer, menu, status=OrderStatus.PREPARING)

    job = api_rider.post(url('job_accept', order.pk)).json()
    assert job['is_mine'] and job['recipient_phone'] and job['can_release'] and job['can_arrive']

    job = api_rider.post(url('job_arrive', order.pk)).json()
    assert job['rider_arrived_at'] and not job['can_arrive']

    response = api_rider.post(url('job_pickup', order.pk))
    assert response.status_code == 400   # ครัวยังทำไม่เสร็จ
    assert 'อาหารพร้อม' in response.json()['detail']

    order_service.transition_order(order, OrderStatus.READY)
    job = api_rider.post(url('job_pickup', order.pk)).json()
    assert job['status'] == OrderStatus.DELIVERING and job['can_complete'] and not job['can_release']

    assert api_rider.post(url('job_complete', order.pk), {}, format='multipart').status_code == 400   # ไม่มีรูป
    response = api_rider.post(
        url('job_complete', order.pk),
        {'photos': [photo(), photo()], 'latitude': str(SHOP_LAT), 'longitude': str(SHOP_LNG)},
        format='multipart',
    )
    assert response.status_code == 200, response.content
    done = response.json()
    assert done['job']['status'] == OrderStatus.COMPLETED and done['photo_count'] == 2
    assert done['today']['jobs'] == 1
    assert DeliveryProof.objects.get(order=order).location is not None
    assert api_rider.get(url('job_done', order.pk)).status_code == 200


@pytest.mark.django_db
def test_other_rider_gets_404_and_cannot_act(api_rider, customer_client, customer, menu):
    order = paid_order(customer_client, customer, menu, status=OrderStatus.READY)
    api_rider.post(url('job_accept', order.pk))
    other = make_api_rider('other@example.test')
    assert other.get(url('job', order.pk)).status_code == 404
    assert other.get(url('job_done', order.pk)).status_code == 404
    assert other.post(url('job_pickup', order.pk)).status_code == 400   # ไม่ใช่งานของคุณ
    assert other.post(url('job_accept', order.pk)).status_code == 400   # มีคนรับแล้ว


@pytest.mark.django_db
def test_accept_requires_online(customer_client, customer, menu):
    offline = make_api_rider('off@example.test', online=False)
    order = paid_order(customer_client, customer, menu)
    response = offline.post(url('job_accept', order.pk))
    assert response.status_code == 400 and 'เริ่มรับงาน' in response.json()['detail']


@pytest.mark.django_db
def test_unknown_job_is_404(api_rider):
    assert api_rider.post(url('job_accept', '00000000-0000-0000-0000-000000000000')).status_code == 404


# --------------------------------------------------------------------------- ประวัติ / รายได้
@pytest.mark.django_db
def test_history_and_earnings(api_rider, customer_client, customer, menu):
    order = paid_order(customer_client, customer, menu, status=OrderStatus.READY)
    api_rider.post(url('job_accept', order.pk))
    history = api_rider.get(url('history'), {'tab': 'active'}).json()
    assert history['tab'] == 'active' and history['jobs'][0]['id'] == str(order.pk)
    assert api_rider.get(url('history'), {'tab': 'hack'}).json()['tab'] == 'all'
    earnings = api_rider.get(url('earnings')).json()
    assert earnings['unpaid_total'] == '0.00' and earnings['payouts'] == []


# --------------------------------------------------------------------------- พิกัด / push
@pytest.mark.django_db
def test_location_saved_only_when_online(api_rider):
    response = api_rider.post(url('location'), {'lat': SHOP_LAT, 'lng': SHOP_LNG, 'accuracy': 10}, format='json')
    assert response.status_code == 200
    assert live_location_service.get(api_rider.user.pk) is not None
    assert api_rider.post(url('location'), {'lat': 0, 'lng': 0}, format='json').status_code == 400

    offline = make_api_rider('off@example.test', online=False)
    assert offline.post(url('location'), {'lat': SHOP_LAT, 'lng': SHOP_LNG}, format='json').status_code == 409


@pytest.mark.django_db
def test_register_device_uses_existing_table(api_rider):
    assert api_rider.post(url('devices'), {'token': 'fcm-abc', 'platform': 'android'}, format='json').status_code == 200
    device = DeviceToken.objects.get(token='fcm-abc')
    assert device.user_id == api_rider.user.pk and device.user_agent == 'tmpp-rider-app/android'
    assert api_rider.post(url('devices'), {'token': ''}, format='json').status_code == 400
    assert api_rider.delete(url('devices'), {'token': 'fcm-abc'}, format='json').status_code == 204
    assert not DeviceToken.objects.get(token='fcm-abc').is_active


def test_android_channel_for_job_notifications():
    assert notify_service._android_channel('job.new') == 'jobs'
    assert notify_service._android_channel('order.paid') == 'default'
