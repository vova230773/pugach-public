from django.http import HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView
from core.models import Resume 
from core.forms import ResumeForm
import time


class CustomHtmxMixin:
    def dispatch(self, request, *args, **kwargs):
        # import pdb; pdb.set_trace()
        self.template_htmx = self.template_name
        if not self.request.META.get("HTTP_HX_REQUEST"):
            self.template_name = "components/include_block.html"
        else:
            time.sleep(1)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        kwargs["template_htmx"] = self.template_htmx
        return super().get_context_data(**kwargs)


class Main(CustomHtmxMixin, TemplateView  ):
    template_name = "main.html"

    def get_context_data(self,**kwargs):
        kwargs["title"] = "Головна"
        return super().get_context_data(**kwargs)


class Cabinet(LoginRequiredMixin, TemplateView):
    template_name = "cabinet_widgets.html"

    def get_context_data(self, **kwargs):
        kwargs["title"] = "Особистий кабінет"
        return super().get_context_data(**kwargs)


class upload_resume(CustomHtmxMixin, TemplateView):
    template_name = "upload.html"

    def get_context_data(self, **kwargs):
        kwargs["title"] = "файли"
        
        context = super().get_context_data(**kwargs)
        context["form"] = ResumeForm()
        all_file=Resume.objects.all()
        context["files"] = all_file
    
        return context

    def post(self, request, *args, **kwargs):
        
        form = ResumeForm(data=request.POST, files=request.FILES)
        if form.is_valid():
            form.save()
            return HttpResponseRedirect(reverse('core:main'))
        else:
            return HttpResponse(form.errors.values())
