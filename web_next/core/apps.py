from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'

    def ready(self):
        from django.db.models.signals import pre_save

        from .images import compress_new_uploads
        pre_save.connect(compress_new_uploads, dispatch_uid="compress_new_uploads")   # every model, every upload
