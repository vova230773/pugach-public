class BaseObjectModule:
    def __init__(self, obj=None, user=None, request=None):
        self.obj = obj
        self.user = user
        self.request = request

    def on_form_open(self, form):
        return form

    def before_validate(self, form):
        pass

    def after_validate(self, form):
        pass

    def before_save(self, form, instance):
        return instance

    def after_save(self, instance):
        pass

    def before_delete(self, instance):
        pass

    def after_delete(self, instance):
        pass


class BaseDocumentModule(BaseObjectModule):
    def post(self):
        pass

    def unpost(self):
        pass
