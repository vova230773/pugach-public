from django.db import models
from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    image = models.ImageField(upload_to='users_images', blank=True, null=True, verbose_name='Аватар')
    phone_number = models.CharField(max_length=10, blank=True, null=True)
    special_rights = models.BooleanField(default=False, verbose_name='Особливі права')
    inn = models.CharField(max_length=10, unique=True, blank=True, null=True, verbose_name="Ідентифікаційний код")
    akod = models.CharField(max_length=12, blank=True, default="", verbose_name="Авторизаційний код")

    @property
    def has_special_rights(self):
        return self.special_rights

    @has_special_rights.setter
    def has_special_rights(self, value):
        self.special_rights = value

    class Meta:
        db_table = 'user'
        verbose_name = 'Пользователя'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return self.username


class PendingRegistration(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)


class RegistrationRateLimit(models.Model):
    key = models.CharField(max_length=64, unique=True)
    window = models.BigIntegerField()
    count = models.PositiveIntegerField(default=0)
