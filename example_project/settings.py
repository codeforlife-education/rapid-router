"""Django settings for example_project project."""

import os

DEBUG = True

BASE_DIR = os.path.dirname(os.path.dirname(__file__))

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "debug": DEBUG,
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.debug",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "sekizai.context_processors.sekizai",
            ],
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": os.getenv("DB_HOST", "db"),
        "NAME": "legacy_rapid_router",
        "USER": "root",
        "PASSWORD": "password",
        "PORT": "5432",
        "ATOMIC_REQUESTS": True,
    }
}

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

USE_I18N = True
USE_L10N = True
USE_TZ = True

TIME_ZONE = "Europe/London"
LANGUAGE_CODE = "en-gb"
LANGUAGES = (("en-gb", "English"), ("lol-us", "Localisation"))

LOCALE_PATHS = [
    # This shouldn't be needed, but it looks like there's an issue with
    # using a language code that's not in `django/conf/locale` - the
    # check_for_language function doesn't recognise it.
    os.path.join(os.path.dirname(__file__), "locale")
]

STATIC_ROOT = os.path.join(BASE_DIR, "static")
STATIC_URL = "/static/"
STATICFILES_DIRS = [os.path.join(BASE_DIR, "game/static")]

ROOT_URLCONF = "example_project.urls"

WSGI_APPLICATION = "example_project.wsgi.application"

INSTALLED_APPS = (
    "game",
    "pipeline",
    "portal",
    "codeforlife.legacy",
    "django.contrib.admin",
    "django.contrib.admindocs",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_extensions",
    "django_reverse_js",
    "django_otp",
    "django_otp.plugins.otp_static",
    "django_otp.plugins.otp_totp",
    "rest_framework",
    "import_export",
    "sekizai",  # for javascript and css management
    "codeforlife.user",
)

MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ALLOWED_HOSTS = ["*"]

# The new Rapid Router frontend's Node server forwards the requests it has no
# route for to this app, passing the browser's host in X-Forwarded-Host. Trust
# it so CSRF origin checks and absolute URLs use the host the browser sees.
USE_X_FORWARDED_HOST = True
PIPELINE_ENABLED = False

PIPELINE = {
    "SASS_ARGUMENTS": "--quiet",
    "COMPILERS": ("game.pipeline_compilers.LibSassCompiler",),
    "STYLESHEETS": {
        "css": {
            "source_filenames": (
                os.path.join(BASE_DIR, "static/portal/sass/bootstrap.scss"),
                os.path.join(BASE_DIR, "static/portal/sass/colorbox.scss"),
                os.path.join(BASE_DIR, "static/portal/sass/styles.scss"),
            ),
            "output_filename": "portal/css/portal.css",
        },
        "popup": {
            "source_filenames": (
                os.path.join(
                    BASE_DIR, "static/portal/sass/partials/_popup.scss"
                ),
            ),
            "output_filename": "portal/css/popup.css",
        },
        "game-scss": {
            "source_filenames": (
                os.path.join(BASE_DIR, "static/game/sass/game.scss"),
            ),
            "output_filename": "game/css/gamestyles.css",
        },
    },
    "CSS_COMPRESSOR": None,
}

STATICFILES_FINDERS = [
    "pipeline.finders.PipelineFinder",
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "pipeline.storage.PipelineManifestStorage",
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

# This is used in common to enable/disable the OneTrust cookie management script
COOKIE_MANAGEMENT_ENABLED = False

CLOUD_STORAGE_PREFIX = "https://storage.googleapis.com/codeforlife-assets/"
SITE_ID = 1

try:
    from example_project.local_settings import *  # pylint: disable=E0611
except ImportError:
    pass

from codeforlife.legacy.csp_config import *

AUTH_USER_MODEL = "user.User"

from codeforlife.settings import GCP_KMS_KEY_URI, SECRET_KEY
