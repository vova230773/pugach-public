from rest_framework import viewsets, permissions
from core.models import licenss,mg
from .serializers import LizSerializer,mgSerializer






class LizViewSet(viewsets.ModelViewSet):
    
    permission_classes = [
        permissions.AllowAny
    ]
    serializer_class = LizSerializer
    def get_queryset(self):
       ggg = self.kwargs['guid']
     
       queryset = licenss.objects.filter(guid=ggg)
       return queryset
    
class LizViewSet2(viewsets.ModelViewSet):
    
    permission_classes = [
        permissions.AllowAny
    ]
    serializer_class = LizSerializer
    def get_queryset(self):
       ggg = self.kwargs['okpo']
       queryset = licenss.objects.filter(okpo=ggg)
       return queryset
 
class LizPOST(viewsets.ModelViewSet):
    serializer_class = LizSerializer

    queryset = licenss.objects.all()
    
    permission_classes = [
        permissions.IsAdminUser
    ]

class mgPOST(viewsets.ModelViewSet):
    serializer_class = mgSerializer

    queryset = mg.objects.all()

    def perform_create(self, serializer):
        # Получение IP-адреса из запроса
        ip_address = self.get_client_ip()
        # Сохранение объекта с IP-адресом
        serializer.save(ip_address=ip_address)

    def get_client_ip(self):
        """Получить IP-адрес клиента из запроса"""
        x_forwarded_for = self.request.META.get("HTTP_X_FORWARDED_FOR")
        if x_forwarded_for:
            ip = x_forwarded_for.split(",")[0]
        else:
            ip = self.request.META.get("REMOTE_ADDR")
        return ip

    permission_classes = [
        permissions.IsAdminUser
    ] 
