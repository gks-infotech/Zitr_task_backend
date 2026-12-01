"""DRF mixin for branch-scoped querysets and create defaults."""
from apps.tenancy.branch_scope import (
    apply_branch_scope,
    assert_object_branch_allowed,
    default_branch_for_create,
)


class BranchScopedMixin:
    """
    Apply active-branch filtering to list/retrieve and stamp branch on create.
    Set branch_scope_field = 'branch_id' (default) on the viewset.
    branch_scope_strict = False includes legacy null-branch rows; True for config data.
    """
    branch_scope_field = 'branch_id'
    branch_scope_strict = True

    def filter_queryset_by_branch(self, qs):
        return apply_branch_scope(
            qs, self.request, field=self.branch_scope_field, strict=self.branch_scope_strict,
        )

    def check_object_branch(self, obj):
        assert_object_branch_allowed(
            obj, self.request, field=self.branch_scope_field, strict=self.branch_scope_strict,
        )

    def get_object(self):
        obj = super().get_object()
        self.check_object_branch(obj)
        return obj

    def branch_create_kwargs(self):
        branch = default_branch_for_create(self.request)
        if getattr(self.request, 'branch_filtering_enabled', False) and branch is None:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({
                'branch': 'Select an organisation unit before creating records.',
            })
        if branch is None:
            return {}
        return {'branch': branch}
