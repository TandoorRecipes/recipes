import datetime
import logging

from gettext import gettext as _

from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.contrib import messages
from django.core.cache import caches

from cookbook.helper.permission_helper import create_space_for_user, get_valid_invite_link, process_invite_token

logger = logging.getLogger(__name__)


class AllAuthCustomAdapter(DefaultAccountAdapter):

    def is_open_for_signup(self, request):
        """
        Whether to allow sign-ups.
        """
        if 'signup_token' in request.session and get_valid_invite_link(request.session['signup_token']):
            return True

        if not settings.ENABLE_SIGNUP:
            return False

        # OAuth callbacks, headless, and other flows: defer to default
        return super(AllAuthCustomAdapter, self).is_open_for_signup(request)


    def save_user(self, request, user, form, commit: bool = True):
        """
        create a default space for new users
        """
        user = super(AllAuthCustomAdapter, self).save_user(request, user, form, commit=commit)
        if not commit or getattr(form, 'sociallogin', None) is not None:
            # Social signup provisions membership in its own adapter.
            return user
        create_space_for_user(user)

        if 'signup_token' in request.session:
            value = request.session['signup_token']
            del request.session['signup_token']
            request.session.modified = True
            process_invite_token(user, value)
        return user

    def send_mail(self, template_prefix, email, context):
        if settings.EMAIL_HOST != '':
            try:
                super(AllAuthCustomAdapter, self).send_mail(template_prefix, email, context)
            except Exception as e:  # dont fail signup just because confirmation mail could not be send
                logger.error(f"Failed to send {template_prefix} email to {email}: {type(e).__name__}: {e}")
        else:
            logger.debug(f"Email not sent (EMAIL_HOST not configured): {template_prefix} to {email}")
