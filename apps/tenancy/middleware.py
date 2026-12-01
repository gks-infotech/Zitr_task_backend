"""Tenancy app middleware for extracting company and branch context."""
from django.utils.functional import SimpleLazyObject


def _get_company(request):
    if hasattr(request, 'user') and request.user.is_authenticated:
        return request.user.company
    return None


def _ensure_branch_context(request):
    """
    Lazily attach branch scope after DRF JWT auth has set request.user.
    Safe to call multiple times.
    """
    if getattr(request, '_branch_context_ready', False):
        return
    request._branch_context_ready = True
    from apps.tenancy.branch_scope import attach_branch_context
    attach_branch_context(request)


class TenantMiddleware:
    """
    Attaches company + branch scope to every request.
    Branch attributes are filled lazily on first use (after JWT auth).
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.company = SimpleLazyObject(lambda: _get_company(request))
        request.branch_filtering_enabled = False
        request.authorised_branch_ids = set()
        request.active_branch_id = None
        request.authorised_branches = []
        request._branch_context_ready = False
        # Helper views/filters call to populate after auth
        request.ensure_branch_context = lambda: _ensure_branch_context(request)
        return self.get_response(request)
