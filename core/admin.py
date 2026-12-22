from django.contrib import admin
from core.models import Resume,licenss,mg

from import_export.admin import ImportExportModelAdmin
from import_export import resources


class licenssResource(resources.ModelResource):
    
    class Meta:

        model=licenss

class licenssAdmin(ImportExportModelAdmin):
    resource_classe=licenssResource
    list_display = [
        "okpo","data_po","create_at","guid","contragent",
     
    ]
    
    search_fields = ["okpo", "data_po","contragent"]
    

admin.site.register(licenss,licenssAdmin)
admin.site.register(Resume)
class mgResource(resources.ModelResource):
    class Meta:
         model=mg
    
class mgAdmin(ImportExportModelAdmin):
    resource_classe=mgResource
    list_display = [
        "okpo","mg","create_at","contragent","ip_address",
     
    ]
    
    search_fields = ["okpo","mg","create_at","contragent","ip_address"]
    

admin.site.register(mg,mgAdmin)

  
