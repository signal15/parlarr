"""ORM models: every submodule is imported so its tables register on ``Base.metadata``."""

import importlib
import pkgutil

for _module in pkgutil.iter_modules(__path__):
    importlib.import_module(f"{__name__}.{_module.name}")
