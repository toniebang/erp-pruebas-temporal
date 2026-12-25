#!/usr/bin/env python
import os
import sys
from pathlib import Path


def main():
    import environ

    # .env puede fijar DJANGO_SETTINGS_MODULE; en producción se define en el entorno.
    environ.Env.read_env(Path(__file__).resolve().parent / ".env")
    if not os.environ.get("DJANGO_SETTINGS_MODULE"):
        sys.exit(
            "Falta DJANGO_SETTINGS_MODULE (config.settings.dev, test o prod). "
            "Defínelo en el entorno o en backend/.env."
        )
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
