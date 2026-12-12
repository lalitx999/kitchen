"""
API ของแอปไรเดอร์ (React Native) — /api/v1/rider/...
ทำแค่: รับ request -> เรียก service/selector เดิมของ apps.delivery -> ส่ง JSON
กฎธุรกิจทั้งหมด (รับงาน, รับอาหาร, ส่งสำเร็จต้องมีรูป, พิกัด) อยู่ใน service ชุดเดียวกับหน้าเว็บ /rider/
จึงเขียนฐานข้อมูลเดิมผ่านทางเดิม ไม่มีทางลัดที่ข้ามการตรวจ

ล็อกอินด้วย DRF Token (header: Authorization: Token <key>) ไม่ใช้ session/cookie ของหน้าเว็บ
"""
from django.db import transaction
from django.http import Http404
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import Role
from apps.accounts.services import auth_service
from apps.core.http import client_ip
from apps.delivery.selectors import job_selector, payout_selector, rider_selector
from apps.delivery.services import job_service, live_location_service, rider_service
from apps.notifications.services import notify_service
from apps.orders.models import OrderStatus

from . import serializers as s
from .permissions import IsActiveRider


def _error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({'detail': message}, status=code)


def _profile_for(user):
    return rider_selector.get_profile(user) or rider_service.ensure_rider_profile(user)


def _my_job_or_404(user, order_id):
    job = job_selector.get_my_job(user, order_id)
    if job is None:
        raise Http404   # งานของคนอื่น = 404 ไม่บอกว่ามีออเดอร์นี้อยู่
    return job


class RiderAPIView(APIView):
    permission_classes = [IsActiveRider]


# --------------------------------------------------------------------------- ล็อกอิน / ออกจากระบบ
class LoginView(APIView):
    """
    อีเมล + รหัสผ่าน -> token ใหม่
    - ใช้ auth_service.authenticate_user เดิม จึงได้ระบบล็อกเมื่อกรอกผิดหลายครั้งเหมือนหน้าเว็บ
    - เฉพาะบทบาทไรเดอร์ บทบาทอื่นไม่ออก token ให้
    - ล็อกอินใหม่ = ลบ token เก่าทิ้ง (ใช้ได้ทีละเครื่อง เครื่องที่หายไปจะใช้ไม่ได้ทันที)
    """
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'rider_login'

    def post(self, request):
        email = str(request.data.get('email', '')).strip()
        password = str(request.data.get('password', ''))
        if not email or not password:
            return _error('กรอกอีเมลและรหัสผ่าน')
        try:
            user = auth_service.authenticate_user(request, email=email, password=password, ip=client_ip(request))
        except auth_service.LoginLocked as exc:
            minutes = max(1, exc.retry_after_seconds // 60)
            return _error(f'กรอกผิดหลายครั้ง ลองใหม่ในอีก {minutes} นาที', status.HTTP_429_TOO_MANY_REQUESTS)
        if user is None:
            return _error('อีเมลหรือรหัสผ่านไม่ถูกต้อง')
        if user.role != Role.RIDER:
            return _error('บัญชีนี้ไม่ใช่บัญชีไรเดอร์', status.HTTP_403_FORBIDDEN)

        with transaction.atomic():
            Token.objects.filter(user=user).delete()
            token = Token.objects.create(user=user)
        profile = _profile_for(user)
        return Response({'token': token.key, 'rider': s.profile_data(user, profile)})


class LogoutView(RiderAPIView):
    """ลบ token + ปิด push ของเครื่องนี้ · ไม่มีงานค้างจะปิดรับงานให้ด้วย (ไม่ให้งานใหม่เด้งหาคนที่ออกไปแล้ว)"""

    def post(self, request):
        user = request.user
        device_token = str(request.data.get('device_token', '')).strip()
        if device_token:
            notify_service.unregister_device(user, device_token)
        if not job_selector.has_active_jobs(user):
            rider_service.force_offline(user)
            live_location_service.clear(user.pk)
        Token.objects.filter(user=user).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- โปรไฟล์ / สถานะ / หน้าแรก
class MeView(RiderAPIView):
    def get(self, request):
        return Response(s.profile_data(request.user, _profile_for(request.user)))


class StatusView(RiderAPIView):
    """เปิด/ปิดรับงาน · ยังมีงานค้างปิดไม่ได้ (เหมือนหน้าเว็บ)"""

    def post(self, request):
        online = request.data.get('online')
        if not isinstance(online, bool):
            return _error('ส่งค่า online เป็น true หรือ false')
        user = request.user
        profile = _profile_for(user)
        if not online and job_selector.has_active_jobs(user):
            return _error('ยังมีงานค้าง ส่งให้เสร็จหรือคืนงานก่อน', status.HTTP_409_CONFLICT)
        profile = rider_service.set_online(profile, online=online)
        if not online:
            live_location_service.clear(user.pk)
        return Response(s.profile_data(user, profile))


class HomeView(RiderAPIView):
    """หน้าแรกของแอป (แอปเรียกทุก 5 วิตอนเปิดหน้าจอ): สถานะ + สรุปวันนี้ + งานของฉัน + งานใหม่"""

    def get(self, request):
        user = request.user
        profile = _profile_for(user)
        available = job_selector.available_jobs() if profile.is_online else []
        return Response({
            'profile': s.profile_data(user, profile),
            'today': s.summary_data(job_selector.today_summary(user)),
            'my_jobs': [s.job_data(job, user) for job in job_selector.my_jobs(user)],
            'available_jobs': [s.job_data(job, user) for job in available],
        })


# --------------------------------------------------------------------------- งาน
class JobDetailView(RiderAPIView):
    """งาน 1 งานของไรเดอร์คนนี้ (ทุกสถานะ) · งานคนอื่น 404"""

    def get(self, request, order_id):
        return Response(s.job_data(_my_job_or_404(request.user, order_id), request.user))


class JobActionView(RiderAPIView):
    """รับงาน / คืนงาน / ถึงร้านแล้ว / รับอาหารแล้ว — action มาจาก URL (ดู urls.py)"""
    action_name = ''

    def post(self, request, order_id):
        user = request.user
        order = job_selector.get_job(order_id)
        if order is None:
            raise Http404
        actions = {
            'accept': lambda: job_service.accept(order, user, profile=_profile_for(user)),
            'release': lambda: job_service.release(order, user),
            'arrive': lambda: job_service.arrive_at_shop(order, user),
            'pickup': lambda: job_service.pick_up(order, user),
        }
        try:
            actions[self.action_name]()
        except job_service.JobError as exc:
            return _error(str(exc))
        if self.action_name == 'release':
            return Response({'released': True, 'id': str(order.pk)})
        return Response(s.job_data(_my_job_or_404(user, order.pk), user))


class JobCompleteView(RiderAPIView):
    """ส่งสำเร็จ: multipart รูป 1-4 รูป (ชื่อฟิลด์ photos) + latitude/longitude (ไม่มีก็ได้)"""
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, order_id):
        user = request.user
        order = job_selector.get_job(order_id)
        if order is None:
            raise Http404
        try:
            job_service.complete(
                order, user, photos=request.FILES.getlist('photos'),
                latitude=request.data.get('latitude'), longitude=request.data.get('longitude'),
            )
        except job_service.JobError as exc:
            return _error(str(exc))
        return Response(_done_data(user, _my_job_or_404(user, order.pk)))


def _done_data(user, job) -> dict:
    minutes = None
    if job.picked_up_at and job.completed_at:
        minutes = max(1, round((job.completed_at - job.picked_up_at).total_seconds() / 60))
    return {
        'job': s.job_data(job, user),
        'minutes': minutes,
        'photo_count': job_selector.proof_photo_count(job),
        'today': s.summary_data(job_selector.today_summary(user)),
    }


class JobDoneView(RiderAPIView):
    """สรุปหลังส่งสำเร็จ (เปิดดูซ้ำได้จากประวัติ)"""

    def get(self, request, order_id):
        job = _my_job_or_404(request.user, order_id)
        if job.status != OrderStatus.COMPLETED:
            return _error('งานนี้ยังส่งไม่สำเร็จ', status.HTTP_409_CONFLICT)
        return Response(_done_data(request.user, job))


# --------------------------------------------------------------------------- ประวัติ / รายได้
class HistoryView(RiderAPIView):
    def get(self, request):
        tab = request.query_params.get('tab', 'all')
        if tab not in job_selector.HISTORY_TABS:
            tab = 'all'
        return Response({
            'tab': tab,
            'days': job_selector.HISTORY_DAYS,
            'jobs': [s.history_row(job) for job in job_selector.history(request.user, tab)],
        })


class EarningsView(RiderAPIView):
    def get(self, request):
        user = request.user
        return Response({
            'today': s.summary_data(job_selector.today_summary(user)),
            'week': s.summary_data(job_selector.week_summary(user)),
            'unpaid_total': s._money(payout_selector.unpaid_total(user)),
            'unpaid_orders': [s.unpaid_row(o) for o in payout_selector.unpaid_orders(user, limit=20)],
            'payouts': [s.payout_row(p) for p in payout_selector.payout_history(user, limit=10)],
        })


# --------------------------------------------------------------------------- พิกัด / push
class LocationView(RiderAPIView):
    """
    พิกัดจากมือถือ (ทำงานได้ทั้งตอนเปิดแอปและตอนอยู่เบื้องหลัง)
    JSON: {lat, lng, accuracy?, heading?, speed?} · ปิดรับงานอยู่ = 409 ให้แอปหยุดส่ง
    """
    parser_classes = [JSONParser]

    def post(self, request):
        user = request.user
        profile = _profile_for(user)
        if not profile.is_online:
            return _error('ปิดรับงานอยู่ ไม่บันทึกตำแหน่ง', status.HTTP_409_CONFLICT)
        data = request.data if isinstance(request.data, dict) else {}
        try:
            location = live_location_service.save(profile, live_location_service.parse(data))
            job_service.check_near_customers(user, location)
        except live_location_service.LocationError as exc:
            return _error(str(exc))
        return Response({'ok': True, 'updated_at': location.updated_at})


class DeviceView(RiderAPIView):
    """ลงทะเบียน FCM token ของแอป (ใช้ตาราง DeviceToken เดิม ส่ง push ผ่าน notify_service เดิม)"""
    parser_classes = [JSONParser]

    def post(self, request):
        platform = str(request.data.get('platform', '')).strip()[:20]
        try:
            notify_service.register_device(
                request.user, str(request.data.get('token', '')), user_agent=f'tmpp-rider-app/{platform}',
            )
        except ValueError as exc:
            return _error(str(exc))
        return Response({'ok': True})

    def delete(self, request):
        notify_service.unregister_device(request.user, str(request.data.get('token', '')).strip())
        return Response(status=status.HTTP_204_NO_CONTENT)
