"""
Shared helper for creating AuditEntry records across all apps.
Import and call log_activity() instead of AuditEntry.objects.create() directly.
"""
import logging
from typing import Optional, Any

logger = logging.getLogger(__name__)


def _get_client_ip(request) -> Optional[str]:
    """Extract the real client IP from request headers."""
    x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded:
        return x_forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def log_activity(
    request,
    action: str,
    obj,
    *,
    object_type: Optional[str] = None,
    object_repr: Optional[str] = None,
    field_changed: Optional[str] = None,
    previous_value: Optional[Any] = None,
    new_value: Optional[Any] = None,
    before_value: Optional[Any] = None,
    after_value: Optional[Any] = None,
    change_reason: Optional[str] = None,
    parent_project_id: Optional[str] = None,
    parent_project_name: Optional[str] = None,
    reschedule_count: Optional[int] = None,
    revision_count: Optional[int] = None,
    visibility: str = 'full_audit',
    metadata: Optional[dict] = None,
) -> None:
    """
    Create an AuditEntry for any action performed on any object.

    Args:
        request:             The current DRF/Django request.
        action:              Action string: 'created', 'updated', 'deleted',
                             'status_changed', 'archived', 'assigned', etc.
        obj:                 The model instance being acted upon.
        object_type:         Override object type label (defaults to class name).
        object_repr:         Override object display name (defaults to str(obj)).
        field_changed:       Which specific field changed, e.g. "Status".
        previous_value:      Structured value before change.
        new_value:           Structured value after change.
        before_value:        Full snapshot before (legacy blob — kept for compat).
        after_value:         Full snapshot after (legacy blob — kept for compat).
        change_reason:       Reason text (On Hold / reschedule / cancellation).
        parent_project_id:   UUID string of the parent project if applicable.
        parent_project_name: Denormalized project name for display.
        reschedule_count:    Which reschedule number this is (1st, 2nd…).
        revision_count:      Which revision cycle this is.
        visibility:          'activity_feed' or 'full_audit' (default).
        metadata:            Extra JSON payload stored in metadata field.
    """
    try:
        from apps.activity_log.models import AuditEntry

        obj_type  = object_type  or type(obj).__name__
        obj_id    = str(getattr(obj, 'id', '') or '')
        obj_label = object_repr  or str(obj)

        AuditEntry.objects.create(
            company             = request.user.company,
            actor               = request.user,
            action              = action,
            ip_address          = _get_client_ip(request),
            object_type         = obj_type,
            object_id           = obj_id,
            object_repr         = obj_label,
            field_changed       = field_changed,
            previous_value      = previous_value,
            new_value           = new_value,
            before_value        = before_value,
            after_value         = after_value,
            change_reason       = change_reason,
            parent_project_id   = parent_project_id,
            parent_project_name = parent_project_name,
            reschedule_count    = reschedule_count,
            revision_count      = revision_count,
            visibility          = visibility,
            metadata            = metadata or {},
        )
    except Exception as e:
        logger.error(
            f"[activity_log] Failed to create AuditEntry for "
            f"action='{action}' on {type(obj).__name__}: {e}"
        )
