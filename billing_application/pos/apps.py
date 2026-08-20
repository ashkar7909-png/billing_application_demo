import copy

from django.apps import AppConfig
from django import VERSION as DJANGO_VERSION
from django.template.context import Context, RenderContext


class PosConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'pos'

    def ready(self):
        # Work around Django 5.1 compatibility issues with Python 3.14's copy behavior.
        if DJANGO_VERSION >= (5, 1) and DJANGO_VERSION < (5, 2):
            def context_copy(self):
                duplicate = Context()
                duplicate.render_context = copy.copy(self.render_context)
                duplicate.dicts = self.dicts[:]
                return duplicate

            def render_context_copy(self):
                duplicate = RenderContext()
                duplicate.dicts = self.dicts[:]
                return duplicate

            Context.__copy__ = context_copy
            RenderContext.__copy__ = render_context_copy
