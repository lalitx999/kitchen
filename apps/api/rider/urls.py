from django.urls import path

from . import views

app_name = 'rider_api'

urlpatterns = [
    path('auth/login/', views.LoginView.as_view(), name='login'),
    path('auth/logout/', views.LogoutView.as_view(), name='logout'),
    path('me/', views.MeView.as_view(), name='me'),
    path('status/', views.StatusView.as_view(), name='status'),
    path('home/', views.HomeView.as_view(), name='home'),
    path('jobs/<uuid:order_id>/', views.JobDetailView.as_view(), name='job'),
    path('jobs/<uuid:order_id>/accept/', views.JobActionView.as_view(action_name='accept'), name='job_accept'),
    path('jobs/<uuid:order_id>/release/', views.JobActionView.as_view(action_name='release'), name='job_release'),
    path('jobs/<uuid:order_id>/arrive/', views.JobActionView.as_view(action_name='arrive'), name='job_arrive'),
    path('jobs/<uuid:order_id>/pickup/', views.JobActionView.as_view(action_name='pickup'), name='job_pickup'),
    path('jobs/<uuid:order_id>/complete/', views.JobCompleteView.as_view(), name='job_complete'),
    path('jobs/<uuid:order_id>/done/', views.JobDoneView.as_view(), name='job_done'),
    path('history/', views.HistoryView.as_view(), name='history'),
    path('earnings/', views.EarningsView.as_view(), name='earnings'),
    path('location/', views.LocationView.as_view(), name='location'),
    path('devices/', views.DeviceView.as_view(), name='devices'),
]
