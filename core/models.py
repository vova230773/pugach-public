from django.db import models


class licenss(models.Model):
    guid = models.CharField(max_length=99,unique=True, verbose_name='guid')
    create_at = models.DateTimeField(blank=True,auto_now_add=True, verbose_name='Дата створення')
    data_po=models.DateTimeField(blank=True, verbose_name='Ліцензія діє по')
    okpo=models.CharField(max_length=10, verbose_name='okpo')
    contragent = models.CharField(max_length=500, verbose_name='назва контрагента')
    link = models.URLField(max_length=500, verbose_name="посилання на акт")

    class Meta:
        db_table = 'licenss'
        verbose_name = 'Ліцензія'
        verbose_name_plural = 'Ліцензії'

class mg(models.Model):
    mg = models.CharField(max_length=500, verbose_name='mg')
    create_at = models.DateTimeField(blank=True,auto_now_add=True, verbose_name='Дата створення')
    okpo=models.CharField(max_length=10, verbose_name='okpo')
    contragent = models.CharField(max_length=500, verbose_name='назва контрагента')
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        db_table = 'mg'
        verbose_name = 'пов'
        verbose_name_plural = 'пов'

class Resume(models.Model):
    
    name = models.CharField(max_length= 255, blank=False, null=False)
    file = models.FileField(upload_to= 'files/',null=True)

    def __repr__(self):
        return 'Resume(%s, %s)' % (self.name, self.file)

    def __str__ (self):
        return self.name
    
    def save(self, *args, **kwargs):
      try:
        this = Resume.objects.get(id=self.id)
        if this.file != self.file:
              this.file.delete()
        
      except: pass
      super(Resume, self).save(*args, **kwargs)
