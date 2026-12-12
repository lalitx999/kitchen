# M17 — API ไรเดอร์ (DRF) สำหรับแอป React Native (11/12/2569)

แอปมือถือไรเดอร์อยู่ที่ `D:\rider` (Expo) · แอปไม่ต่อฐานข้อมูลตรง แต่ยิง API ที่นี่ ซึ่งเรียก service/selector เดิมของ `apps.delivery`
จึงอ่าน/เขียนฐานข้อมูลเดิมผ่านกฎเดิมทุกข้อ · หน้าเว็บ `/rider/` ยังใช้ได้เหมือนเดิม (ใช้สลับกันได้)

## 1. ทำไมเลือกแบบนี้
| เรื่อง | เลือก | ไม่เลือก / เหตุผล |
|---|---|---|
| ทำ API | DRF ใน Django เดิม (`apps/api/`) | ต่อ DB ตรงจากแอป: รหัส DB อยู่ในมือถือ + ข้ามกฎใน service ทั้งหมด → ห้ามเด็ดขาด |
| ล็อกอิน | DRF Token (1 token ต่อไรเดอร์) | JWT: ต้องมี refresh/blacklist เกินจำเป็นสำหรับไรเดอร์ 1 คน · Token ลบทิ้งได้ทันที |
| สิทธิ์ | `IsActiveRider` (role RIDER + is_active) | ตรงกับ `@role_required(Role.RIDER)` ของหน้าเว็บ |
| Session ของเว็บ | **ไม่เปิด** `SessionAuthentication` ใน API | cookie หน้าเว็บเรียก API ไม่ได้ → API ไม่ต้องกังวล CSRF |
| Renderer | JSON อย่างเดียว | ไม่เปิดหน้า browsable API บน production |

## 2. Endpoint (`/api/v1/rider/...`)
| Method | Path | เรียกของเดิม |
|---|---|---|
| POST | `auth/login/` `{email,password}` → `{token, rider}` | `auth_service.authenticate_user` (ล็อกเมื่อผิดหลายครั้ง) · บทบาทอื่น 403 · ล็อกอินใหม่ลบ token เก่า |
| POST | `auth/logout/` `{device_token?}` | ลบ token, ปิด push เครื่องนี้, ไม่มีงานค้าง = ปิดรับงาน |
| GET | `me/` · `home/` | profile, `today_summary`, `my_jobs`, `available_jobs` (เฉพาะตอนเปิดรับงาน) |
| POST | `status/` `{online: bool}` | `rider_service.set_online` · มีงานค้างปิดไม่ได้ = 409 |
| GET | `jobs/<id>/` · `jobs/<id>/done/` | `get_my_job` (งานคนอื่น 404) |
| POST | `jobs/<id>/accept|release|arrive|pickup/` | `job_service.*` · ผิดกฎ = 400 `{detail}` ภาษาไทย |
| POST | `jobs/<id>/complete/` multipart `photos` (1-4) + `latitude`/`longitude` | `job_service.complete` |
| GET | `history/?tab=all|active|done|cancelled` · `earnings/` | `job_selector.history`, `payout_selector.*` |
| POST | `location/` `{lat,lng,accuracy?,heading?,speed?}` | `live_location_service` · ปิดรับงาน = 409 (แอปหยุดส่ง) |
| POST/DELETE | `devices/` `{token, platform}` | `notify_service.register_device` (ตาราง DeviceToken เดิม) |

- เงิน/ระยะส่งเป็น string (`"45.00"`) กันทศนิยมเพี้ยน
- ชื่อ/เบอร์ลูกค้าส่งเฉพาะงานที่รับแล้ว · ส่ง `can_accept/can_release/can_arrive/can_pickup/can_complete` ให้แอปแสดงปุ่ม (กฎจริงตรวจซ้ำใน service ทุกครั้ง)

## 3. แก้ของเดิม
- `notify_service.send_push`: เพิ่ม `android=AndroidConfig(...)` และ `apns=...` → แอปที่ปิดอยู่ขึ้นแจ้งเตือนได้ · token เว็บไม่สนใจส่วนนี้ · ช่อง Android: `job.*` → `jobs`, อื่นๆ → `default`
- test เดิม `FakeMessaging` เพิ่มเมธอด Android/APNS
- `config/settings/base.py`: `rest_framework`, `rest_framework.authtoken`, `apps.api`, `REST_FRAMEWORK` (throttle ล็อกอิน `API_LOGIN_RATE`, `NUM_PROXIES=1` เพราะอยู่หลัง Caddy)
- `config/urls.py`: `api/` · `requirements/base.txt`: `djangorestframework` · `.env.example`: `API_LOGIN_RATE`

## 4. ไฟล์ใหม่
`apps/api/{__init__,apps,urls}.py`, `apps/api/rider/{permissions,serializers,views,urls}.py`, `apps/api/tests/test_rider_api.py`

## 5. ตรวจสอบ
- AI (เครื่อง Windows ของ user ตามที่ user สั่งให้รัน, ไม่มี Docker: Python 3.12 จาก micromamba + PostgreSQL 17.6/PostGIS 3.7 แบบ zip ที่ port **5434** เพราะ 5433 เป็น SSH tunnel ไป server): `check` ผ่าน, `makemigrations --check` ไม่มีค้าง, `migrate` ผ่าน, `apps/api` **18 passed**, ทั้งโปรเจกต์ 321 passed + 2 failed ที่เป็นเรื่อง Windows ไม่เกี่ยวกับโมดูลนี้ (อ่านไฟล์เป็น cp874 ถ้าไม่ตั้ง `PYTHONUTF8=1` · ทดสอบสิทธิ์ไฟล์ 600 ซึ่ง Windows ไม่มี)
- test ใหม่ 18 ข้อ: ล็อกอิน/แทน token เก่า, รหัสผิด, บทบาทอื่น 403, ล็อกเมื่อผิดซ้ำ, ไม่มี token 401, บัญชีถูกปิด 401, session เว็บเรียก API ไม่ได้, logout, งานใหม่เฉพาะตอนเปิดรับงาน, ปิดรับงานตอนมีงานค้าง 409, ครบเส้นทาง accept→arrive→pickup→complete (รูป 2 รูป + พิกัด), งานคนอื่น 404, รับงานต้องเปิดรับงาน, ประวัติ/รายได้, พิกัด, ลงทะเบียน device, ช่อง Android
- `home/` ใช้ 7 query คงที่ ไม่ว่ามีงานกี่งาน (วัดจริงทั้ง 1+2 และ 3+3 งาน) → ล็อกไว้ใน `test_home_query_count_does_not_grow_with_jobs`

## R0 (user รันเอง)
```
pip install -r requirements/local.txt            # ได้ djangorestframework
python manage.py migrate                         # authtoken (ตาราง authtoken_token)
python -m pytest apps/api apps/notifications apps/delivery
```
บน server: build image ใหม่ แล้ว `dc exec web python manage.py migrate`

## 6. คำถามทบทวน (กฎข้อ 8)
1. ทำไม API นี้ไม่เปิด SessionAuthentication ทั้งที่หน้าเว็บใช้ session อยู่แล้ว
2. ถ้ามือถือไรเดอร์หาย เจ้าของร้านต้องทำอะไรให้ token ในเครื่องนั้นใช้ไม่ได้ (มี 2 วิธี)
3. ทำไม `jobs/<id>/` ของงานคนอื่นตอบ 404 ไม่ใช่ 403
