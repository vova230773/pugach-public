from django import forms

from news.models import NewsNote, UserNews


class UserNewsForm(forms.ModelForm):
    REGULAR_MAX_FILE_SIZE = 3 * 1024 * 1024
    SPECIAL_MAX_FILE_SIZE = 100 * 1024 * 1024

    class Meta:
        model = UserNews
        fields = (
            "original_url",
            "country",
            "event_time",
            "sentence_summary",
            "title",
            "paragraph_summary",
            "attachment",
        )
        widgets = {
            "country": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Наприклад: Україна",
                }
            ),
            "event_time": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": "Наприклад: 01.09.2026 14:30 або близько 03:00",
                }
            ),
            "title": forms.Textarea(
                attrs={
                    "class": "form-control auto-resize-textarea auto-resize-textarea--compact",
                    "rows": 1,
                }
            ),
            "sentence_summary": forms.Textarea(
                attrs={
                    "class": "form-control auto-resize-textarea auto-resize-textarea--compact auto-resize-textarea--sentence",
                    "rows": 1,
                }
            ),
            "paragraph_summary": forms.Textarea(
                attrs={
                    "class": "form-control auto-resize-textarea auto-resize-textarea--paragraph",
                    "rows": 6,
                }
            ),
            "original_url": forms.URLInput(
                attrs={"class": "form-control", "placeholder": "https://"}
            ),
            "attachment": forms.ClearableFileInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        max_size_mb = 100 if getattr(user, "has_special_rights", False) else 3
        self.fields["attachment"].help_text = (
            f"Максимальний розмір файлу: {max_size_mb} МБ."
        )

    def clean_attachment(self):
        attachment = self.cleaned_data.get("attachment")
        uploaded_attachment = self.files.get("attachment")
        if not uploaded_attachment:
            return attachment

        max_size = (
            self.SPECIAL_MAX_FILE_SIZE
            if getattr(self.user, "has_special_rights", False)
            else self.REGULAR_MAX_FILE_SIZE
        )
        if uploaded_attachment.size > max_size:
            max_size_mb = max_size // (1024 * 1024)
            raise forms.ValidationError(
                f"Файл завеликий. Максимальний розмір: {max_size_mb} МБ."
            )
        return attachment


class NewsNoteForm(forms.ModelForm):
    class Meta:
        model = NewsNote
        fields = ("text",)
        widgets = {
            "text": forms.Textarea(
                attrs={
                    "class": "form-control auto-resize-textarea auto-resize-textarea--note",
                    "rows": 4,
                    "placeholder": "Напишіть примітку…",
                }
            )
        }


class PresentationNewsForm(UserNewsForm):
    class Meta(UserNewsForm.Meta):
        fields = ("original_url", "event_time", "title", "paragraph_summary", "attachment")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.journal_kind = UserNews.PRESENTATIONS
        self.instance.country = ""
        self.instance.sentence_summary = ""

    def clean_original_url(self):
        url = self.cleaned_data["original_url"]
        existing = UserNews.objects.filter(journal_kind=UserNews.PRESENTATIONS, original_url=url)
        if self.instance.pk:
            existing = existing.exclude(pk=self.instance.pk)
        if existing.exists():
            raise forms.ValidationError("Ця новина вже є в журналі презентацій.")
        return url
