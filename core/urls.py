from django.urls import path, re_path
from core.api import LizPOST, LizViewSet,LizViewSet2,mgPOST
from core import views
from rest_framework.routers import DefaultRouter


app_name = 'core'
router = DefaultRouter()
router.register(r'liz',LizPOST)
router.register(r'mg',mgPOST)

urlpatterns = [
    path('', views.Cabinet.as_view(), name='cabinet'),
    path('main/', views.Main.as_view(), name='main'),
    path('upload_resume/',views.upload_resume.as_view(), name = "files" ),
    re_path('^liz/(?P<guid>.+)/$', LizViewSet.as_view({'get': 'list'})),
    re_path('^lz/(?P<okpo>.+)/$', LizViewSet2.as_view({'get': 'list'})),
]
urlpatterns += router.urls
