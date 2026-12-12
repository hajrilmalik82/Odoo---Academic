import functools
import logging

from psycopg2 import IntegrityError, OperationalError
from werkzeug.exceptions import HTTPException

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request
from odoo.tools import str2bool

_FLASH_ERROR_KEY = 'campus_portal_error'
_FLASH_SUCCESS_KEY = 'campus_portal_success'

_ALLOWED_REPORT_TYPES = frozenset({'pdf', 'html'})

# PostgreSQL SQLSTATE codes that Odoo's HTTP dispatcher retries automatically
# on a fresh REPEATABLE READ snapshot (serialization_failure, deadlock_detected,
# lock_not_available). Swallowing them inside a controller breaks concurrency
# control and leaves the PostgreSQL transaction aborted.
_PG_CONCURRENCY_RETRY_CODES = frozenset(('40001', '40P01', '55P03'))


def redirect_with_error(url, message):
    """Store an error flash message in the user's session and redirect cleanly."""
    request.session[_FLASH_ERROR_KEY] = str(message)
    return request.redirect(url)


def redirect_with_success(url, message):
    """Store a success flash message in the user's session and redirect cleanly."""
    request.session[_FLASH_SUCCESS_KEY] = str(message)
    return request.redirect(url)


def pop_flash_error():
    """Consume only the error flash message without touching success banners."""
    return request.session.pop(_FLASH_ERROR_KEY, None)


def pop_flash_messages(include_success=True):
    """Consume one-shot portal flash banners from the user's session."""
    return {
        'error': request.session.pop(_FLASH_ERROR_KEY, None),
        'success': request.session.pop(_FLASH_SUCCESS_KEY, None) if include_success else None,
    }


_PG_INT4_MAX = 2147483647


def is_valid_pg_int4_id(record_id):
    """Return True iff ``record_id`` is a positive 32-bit PostgreSQL integer ID."""
    return (
        isinstance(record_id, int)
        and not isinstance(record_id, bool)
        and 0 < record_id <= _PG_INT4_MAX
    )


def get_own_record(model_name, record_id, student_field='student_id'):
    """Return ``model_name`` record ``record_id`` if owned by the logged-in student, else empty."""
    Model = request.env[model_name].sudo()
    if request.env.user._is_public() or not is_valid_pg_int4_id(record_id):
        return Model.browse()
    partner = request.env.user.partner_id
    record = Model.browse(record_id).exists()
    if not record or record[student_field] != partner:
        return Model.browse()
    return record


def ensure_active_student(partner, message=None):
    """Raise UserError unless ``partner`` is an active student.

    Defined as a module-level function rather than a CustomerPortal method so
    multiple portal controllers never overwrite each other in CustomerPortal's
    merged runtime MRO.
    """
    if not partner.is_student or partner.student_status != 'active':
        raise UserError(message or partner.env._("Only active students can perform this action."))


def normalize_report_params(report_type, download):
    """Whitelist ``report_type`` to pdf/html and safely coerce ``download``."""
    if report_type not in _ALLOWED_REPORT_TYPES:
        report_type = 'pdf'
    if not isinstance(download, bool):
        download = str2bool(str(download), default=False)
    return report_type, download


def report_errors_to(url_for, logger=None, integrity_message=None):
    """Wrap a portal POST route in a savepoint and convert errors into redirects.

    Concurrency errors and Werkzeug HTTP exceptions are explicitly re-raised so
    Odoo's transaction retry loop and standard HTTP error handling keep working.
    """
    log = logger or logging.getLogger(__name__)

    def decorator(route):
        @functools.wraps(route)
        def wrapper(self, *args, **kwargs):
            try:
                with request.env.cr.savepoint():
                    return route(self, *args, **kwargs)
            except HTTPException:
                raise
            except OperationalError as error:
                if getattr(error, 'pgcode', None) in _PG_CONCURRENCY_RETRY_CODES:
                    raise
                log.exception(
                    "%s failed with database error for user %s",
                    route.__name__,
                    request.env.user.login,
                )
                return redirect_with_error(url_for(*args, **kwargs), request.env._("A system error occurred."))
            except (ValidationError, UserError) as error:
                message = error.args[0] if error.args else request.env._("The action could not be completed.")
                return redirect_with_error(url_for(*args, **kwargs), message)
            except AccessError:
                log.warning(
                    "%s denied access for user %s",
                    route.__name__,
                    request.env.user.login,
                )
                return redirect_with_error(
                    url_for(*args, **kwargs),
                    request.env._("You do not have permission to perform this action."),
                )
            except IntegrityError:
                log.warning(
                    "%s hit IntegrityError for user %s",
                    route.__name__,
                    request.env.user.login,
                    exc_info=True,
                )
                msg = integrity_message or request.env._(
                    "That class or action conflicts with an existing registration rule."
                )
                return redirect_with_error(url_for(*args, **kwargs), msg)
            except Exception:
                log.exception(
                    "%s failed for user %s", route.__name__, request.env.user.login,
                )
                return redirect_with_error(url_for(*args, **kwargs), request.env._("A system error occurred."))

        return wrapper

    return decorator
