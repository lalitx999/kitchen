# M16 — ค่าส่งจากระยะทางถนนจริง (Google Routes API) (9/12/2569)

## 1. ปัญหา
`pricing_service.distance_km()` เดิมใช้ PostGIS `Distance` = **เส้นตรง** จากร้านถึงหมุดลูกค้า ซึ่งสั้นกว่าทางที่ไรเดอร์ขี่จริง
- เคสจริง TM261122-5UD6: ระบบคิด 9.61 กม. → ค่าส่ง ฿72 / ไรเดอร์ ฿60 · ขี่จริง ~13 กม. → ควรเป็น ฿90 / ฿75
- สูตร `quote_for_distance` (เหมา `delivery_base_km` แรก แล้ว กม.ที่เกินปัดขึ้น) **ถูกอยู่แล้ว ไม่แก้** — แก้แค่ที่มาของตัวเลข กม.

## 2. ทางเลือกที่พิจารณา (user เลือก A)
| | ทางเลือก | ข้อดี | ข้อเสีย |
|---|---|---|---|
| **A** | **Google Routes API (ระยะถนน)** | ตรงกับทางที่ขี่จริง | มีค่าใช้จ่ายเมื่อเกินโควตาฟรี, ต้องเรียก API ภายนอก |
| B | เส้นตรง × ตัวคูณ (เช่น 1.35) | ฟรี ไม่พึ่งภายนอก | ตัวเลขเดา ผิดมากในบางพื้นที่ (แม่น้ำ/ทางด่วน) — ขัดกฎ "ไม่มีข้อมูลปลอม" |
| C | OSRM ตั้งเองบน VPS | ฟรี ไม่จำกัด | ต้องดูแลเซิร์ฟเวอร์แผนที่เพิ่ม ใช้ RAM มาก |

## 3. ทำไมเรียก API ภายนอก "ใน request" ได้ (ข้อยกเว้นของ CLAUDE.md ข้อ 3)
กฎปกติ: เรียก API ภายนอก → Celery task · แต่ค่าส่งต้องตอบลูกค้า **ทันที** ตอนปักหมุด ถ้าส่งเข้า Celery ก็ต้องรอผลอยู่ดี (ไม่ได้อะไร)

ทางเลือกที่ดู:
1. **(ใช้) เรียกตรงใน request + timeout สั้น + cache** — timeout (เชื่อมต่อ 3 วิ, อ่าน 5 วิ) ไม่ค้าง worker นาน · ผลเก็บ Redis 30 วัน
2. เรียกเฉพาะตอนลูกค้า "ยืนยันหมุด" (ปุ่มแยก) — ประหยัดกว่าเล็กน้อย แต่เพิ่มขั้นตอนให้ลูกค้า และหน้าเช็กเอาต์ debounce 350ms + cache อยู่แล้ว จึงไม่คุ้ม
3. Celery + HTMX polling — ซับซ้อนเกินเหตุ เวลารอเท่าเดิม

ป้องกันผลข้างเคียง:
- **cache key** = โหมดเดินทาง + พิกัดร้าน + พิกัดลูกค้า ปัด 4 ตำแหน่ง (~11 ม.) · ส่งพิกัดที่ปัดแล้วให้ Google ด้วย เพื่อให้ค่าใน cache ตรงกับที่ถามจริง · ร้านย้ายพิกัด = key ใหม่อัตโนมัติ
- ตอนกดสั่ง (`order_service.place_order`) คิดซ้ำด้วยฟังก์ชันเดียวกัน → เจอใน cache → **ไม่เรียก Google ซ้ำ และตัวเลขตรงกับที่ลูกค้าเห็น**
- เรียกนอก `transaction.atomic()` → ไม่ถือ lock ฐานข้อมูลระหว่างรอ Google
- จำกัด **20 การเรียกใหม่ / ผู้ใช้ / 10 นาที** (ที่เจอใน cache ไม่นับ) กันลากหมุดรัวๆ จนเปลืองโควตา → เกินแล้วขึ้น "ปักหมุดบ่อยเกินไป รอสักครู่แล้วลองใหม่"
- error ไม่ถูก cache → ลองใหม่ได้ทันที

## 4. ล้มเหลว = ไม่มีระยะสำรอง
ไม่มี key / Google error (4xx, 5xx) / timeout / ตอบไม่ใช่ JSON / `routes` ว่าง (หาเส้นทางไม่ได้) →
`RouteDistanceError` → `pricing_service.InvalidLocation("คำนวณระยะทางไม่ได้ ลองใหม่")`
- หน้าเช็กเอาต์แสดงข้อความในกล่องค่าส่ง · กดสั่งแล้วขึ้น error ในฟอร์ม · **ไม่สร้างออเดอร์**
- ไม่ถอยกลับไปใช้เส้นตรงหรือตัวคูณ (กฎโปรเจกต์: ไม่มีข้อมูลปลอม)
- log: `logger.warning` บอก status code (ไม่ log key) · 403 ส่วนใหญ่ = key ผิด / ยังไม่เปิด Routes API / IP ไม่ตรงกับที่จำกัด

## 5. Request ที่ส่ง (ตาม docs ทางการ ตรวจ 9/12/2569)
```
POST https://routes.googleapis.com/directions/v2:computeRoutes
X-Goog-Api-Key: <GOOGLE_ROUTES_API_KEY>
X-Goog-FieldMask: routes.distanceMeters
{"origin": {"location": {"latLng": {...ร้าน}}}, "destination": {...หมุด}, "travelMode": "TWO_WHEELER"}
```
- TWO_WHEELER รองรับประเทศไทย (หน้า coverage-two-wheeled) · Google ระบุว่ายังเป็น beta
- ไม่ส่ง `routingPreference` (ค่าเริ่มต้น = ไม่คิดจราจร) → ระยะคงที่ cache ได้
- `distanceMeters` ไม่มีใน route = 0 เมตร (proto3 ไม่ส่งค่า 0)

### ค่าใช้จ่าย (สำคัญ)
| โหมด (`GOOGLE_ROUTES_TRAVEL_MODE`) | SKU | ฟรี/เดือน | หลังจากนั้น |
|---|---|---|---|
| `TWO_WHEELER` (ค่าเริ่มต้น, มอเตอร์ไซค์) | Compute Routes **Enterprise** | 1,000 ครั้ง | $15 / 1,000 ครั้ง |
| `DRIVE` (รถยนต์) | Compute Routes Essentials | 10,000 ครั้ง | $5 / 1,000 ครั้ง |

นับเฉพาะครั้งที่ไม่เจอใน cache (หมุดใหม่) · ถ้าเกินโควตาบ่อย เปลี่ยนเป็น `DRIVE` ใน `.env` ได้ทันที (ระยะรถยนต์ใกล้เคียงมอเตอร์ไซค์ แต่บางเส้นอาจไกลกว่าเล็กน้อย) · แนะนำตั้ง **budget alert** ใน Google Cloud Billing

## 6. ขอบเขต
- ใช้ที่ `checkout_quote` (HTMX) และ `order_service.place_order` — ฟังก์ชันเดียวกัน `pricing_service.quote_delivery`
- `fee_table` ตัวอย่างค่าส่งในหน้าข้อมูลร้าน Console ไม่เกี่ยว (ใช้ กม. สมมติ)
- **ออเดอร์เก่าไม่แตะ** (`distance_km` ที่บันทึกแล้วคงเดิม) · ไม่มี migration
- ระยะ "ห่างจากบ้าน" ในหน้าติดตามไรเดอร์ (`job_selector`) ยังเป็นเส้นตรงเหมือนเดิม (แค่แสดงผล ไม่เกี่ยวเงิน)
- หน้าเช็กเอาต์เปลี่ยนข้อความเป็น "ระยะทางถนนประมาณ X กม."

## 7. ตั้งค่า
- `.env`: `GOOGLE_ROUTES_API_KEY` (key ฝั่งเซิร์ฟเวอร์ แยกจาก `GOOGLE_MAPS_API_KEY` ของหน้าเว็บ) · `GOOGLE_ROUTES_TRAVEL_MODE` = `TWO_WHEELER` | `DRIVE`
- Google Cloud: เปิด **Routes API** → สร้าง API key → API restrictions = Routes API อย่างเดียว → Application restrictions = IP addresses = IP ของ VPS

## 8. ไฟล์
- ใหม่: `apps/orders/services/route_distance_service.py`, `apps/orders/tests/test_road_distance.py`
- แก้: `pricing_service.py` (ใช้ระยะถนน), `order_service.py` (จับ error ตอนคิดค่าส่ง), `views.py` (ส่ง requester_id), `templates/orders/_quote.html`, `config/settings/base.py`, `.env.example`, `deploy/env.production.example`
- test อื่นทั้งหมด: `conftest.py` แทน Google ด้วยเส้นตรง (ห้ามเรียกเน็ตจริงใน test) · test ของโมดูลนี้ใช้ marker `real_routes` แล้ว mock `requests.post` เอง

## 9. ผลทดสอบ
`pytest` ทั้งหมด 307 ผ่าน (ใหม่ 20: 13 กม. → ฿90/฿75, ออเดอร์ตรงกับ quote + ไม่เรียกซ้ำ, cache hit, error ไม่ถูก cache, จำกัดต่อผู้ใช้, ล้มเหลว 7 แบบ, ไม่มี key, ล้มเหลวแล้วไม่สร้างออเดอร์ 3 แบบ, เกินระยะด้วย กม.ถนน)

## 10. ยังเปิดอยู่ / คิดต่อ
- ถ้าโควตา Enterprise ไม่พอ → สลับ `DRIVE` หรือพิจารณา OSRM (ทางเลือก C)
- Google ระบุว่า two-wheeler ยัง beta — ถ้าผลแปลก สลับ `DRIVE` ได้โดยไม่ต้องแก้โค้ด
