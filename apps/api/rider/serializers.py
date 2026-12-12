"""
แปลงข้อมูลจาก selector เดิมเป็น JSON สำหรับแอปไรเดอร์ (อ่านอย่างเดียว)
- ใช้ฟังก์ชันธรรมดาแทน ModelSerializer: ข้อมูลมาจาก .only() ของ selector อยู่แล้ว
  ถ้าใช้ ModelSerializer เผลอแตะฟิลด์ที่ไม่ได้ดึงมาจะเกิด query เพิ่มทีละแถว (N+1)
- เงิน/ระยะส่งเป็น string ("45.00") ไม่ใช่ float กันทศนิยมเพี้ยน แอปแปลงเองตอนแสดง
- ชื่อ/เบอร์ลูกค้าส่งให้เฉพาะงานที่ไรเดอร์คนนี้รับแล้ว (งานที่ยังไม่รับเห็นแค่ที่อยู่ ระยะ ค่าส่ง)
"""
from apps.orders.models import OrderStatus
from apps.orders.services.order_service import ASSIGNABLE_STATUSES


def _dt(value):
    return value.isoformat() if value else None


def _money(value):
    return None if value is None else f'{value:.2f}'


def _point(point):
    if point is None:
        return None
    return {'lat': point.y, 'lng': point.x}


def profile_data(user, profile) -> dict:
    return {
        'id': str(user.pk),
        'full_name': user.full_name,
        'email': user.email,
        'phone': user.phone,
        'vehicle_plate': profile.vehicle_plate,
        'is_online': profile.is_online,
        'online_since': _dt(profile.online_since),
    }


def summary_data(summary: dict) -> dict:
    return {'jobs': summary['jobs'] or 0, 'earned': _money(summary['earned']), 'km': _money(summary['km'])}


def _items(order) -> list[dict]:
    return [
        {
            'name': item.name,
            'quantity': item.quantity,
            'options': [opt.get('name', '') for opt in (item.options or []) if isinstance(opt, dict)],
            'note': item.note,
        }
        for item in order.items.all()   # prefetch จาก selector แล้ว ไม่เกิด query เพิ่ม
    ]


def job_data(order, rider) -> dict:
    """งาน 1 งาน (ใช้ทั้งงานใหม่และงานของฉัน) · order ต้องมาจาก job_selector (มี branch + items)"""
    mine = order.rider_id == rider.pk
    branch = order.branch
    data = {
        'id': str(order.pk),
        'order_number': order.order_number,
        'status': order.status,
        'status_label': OrderStatus(order.status).label,
        'is_mine': mine,
        'rider_fee': _money(order.rider_fee),
        'distance_km': _money(order.distance_km),
        'total': _money(order.total),
        'paid_at': _dt(order.paid_at),
        'rider_assigned_at': _dt(order.rider_assigned_at),
        'rider_arrived_at': _dt(order.rider_arrived_at),
        'picked_up_at': _dt(order.picked_up_at),
        'completed_at': _dt(order.completed_at),
        'address_text': order.address_text,
        'address_note': order.address_note,
        'customer_location': _point(order.delivery_location),
        'note': order.note,
        'branch': {
            'name': branch.name,
            'phone': branch.phone,
            'address': branch.address,
            'location': _point(branch.location),
        },
        'items': _items(order),
        # ปุ่มที่กดได้ตอนนี้ ให้แอปไม่ต้องเดากฎเอง (กฎจริงตรวจซ้ำใน job_service ทุกครั้ง)
        'can_accept': not mine and order.rider_id is None and order.status in ASSIGNABLE_STATUSES,
        'can_release': mine and order.status in ASSIGNABLE_STATUSES,
        'can_arrive': mine and order.status in ASSIGNABLE_STATUSES and order.rider_arrived_at is None,
        'can_pickup': mine and order.status == OrderStatus.READY,
        'can_complete': mine and order.status == OrderStatus.DELIVERING,
    }
    if mine:
        data['recipient_name'] = order.recipient_name
        data['recipient_phone'] = order.recipient_phone
    return data


def history_row(order) -> dict:
    return {
        'id': str(order.pk),
        'order_number': order.order_number,
        'status': order.status,
        'status_label': OrderStatus(order.status).label,
        'branch_name': order.branch.name,
        'address_text': order.address_text,
        'rider_fee': _money(order.rider_fee),
        'distance_km': _money(order.distance_km),
        'rider_assigned_at': _dt(order.rider_assigned_at),
        'completed_at': _dt(order.completed_at),
        'cancelled_at': _dt(order.cancelled_at),
        'cancelled_reason': order.cancelled_reason,
    }


def unpaid_row(order) -> dict:
    return {
        'id': str(order.pk),
        'order_number': order.order_number,
        'completed_at': _dt(order.completed_at),
        'distance_km': _money(order.distance_km),
        'rider_fee': _money(order.rider_fee),
    }


def payout_row(payout) -> dict:
    return {
        'id': str(payout.pk),
        'amount': _money(payout.amount),
        'job_count': payout.job_count,
        'first_job_at': _dt(payout.first_job_at),
        'last_job_at': _dt(payout.last_job_at),
        'note': payout.note,
        'paid_at': _dt(payout.created_at),
    }
