# Python 3.14 compatibility patch for Django 5.0 BaseContext.__copy__
try:
    from django.template.context import BaseContext
    def _basecontext_copy(self):
        dup = object.__new__(self.__class__)
        dup.__dict__.update(self.__dict__)
        dup.dicts = self.dicts[:]
        return dup
    BaseContext.__copy__ = _basecontext_copy
except Exception:
    pass
