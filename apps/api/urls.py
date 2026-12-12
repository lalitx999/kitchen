"""API สำหรับแอปมือถือ แยกเวอร์ชันใน URL (/api/v1/) เปลี่ยนรูปแบบในอนาคตได้โดยแอปรุ่นเก่ายังใช้ได้"""
from django.urls import include, path

urlpatterns = [
    path('v1/rider/', include('apps.api.rider.urls')),
]
