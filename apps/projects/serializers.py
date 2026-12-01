from rest_framework import serializers
from .models import Project, StageInstance
from apps.tasks.models import TaskStatus
from apps.users.models import Role, User


class StageInstanceSerializer(serializers.ModelSerializer):
    task_summary = serializers.SerializerMethodField()
    health = serializers.SerializerMethodField()
    performance = serializers.SerializerMethodField()
    tasks = serializers.SerializerMethodField()
    predefined_tasks = serializers.SerializerMethodField()
    owner_name = serializers.SerializerMethodField()
    owner_avatar = serializers.SerializerMethodField()
    actual_hours = serializers.SerializerMethodField()
    estimated_hours = serializers.SerializerMethodField()
    project_planned_start_date = serializers.DateField(source='project.planned_start_date', read_only=True)
    project_planned_end_date = serializers.DateField(source='project.planned_end_date', read_only=True)
    team_size = serializers.SerializerMethodField()

    # Explicit owner field: nullable, accepts any UUID from the same company.
    # Using PrimaryKeyRelatedField with allow_null=True so the field can be
    # cleared (owner=null) or set to any active user in the organisation.
    owner = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(),
        allow_null=True,
        required=False,
    )

    class Meta:
        model = StageInstance
        fields = '__all__'
        read_only_fields = ('company',)

    def _get_filtered_tasks(self, obj):
        # Assignees with implied project access may view all stage tasks (view-only
        # for unassigned work is enforced by task APIs + frontend).
        # Newest-created tasks first (stable tie-break on id).
        return list(obj.tasks.all().order_by('-created_at', '-id'))

    def get_owner_name(self, obj):
        return obj.owner.full_name if obj.owner else None

    def get_owner_avatar(self, obj):
        if obj.owner and getattr(obj.owner, 'avatar_url', None):
            return obj.owner.avatar_url
        return None

    def get_actual_hours(self, obj):
        return sum((t.total_actual_hours or 0) for t in obj.tasks.all())

    def get_estimated_hours(self, obj):
        return sum((t.estimated_hours or 0) for t in obj.tasks.all())

    def get_team_size(self, obj):
        return len(set(t.assignee_id for t in obj.tasks.all() if t.assignee_id))

    def get_tasks(self, obj):
        from apps.tasks.serializers import TaskSerializer
        return TaskSerializer(self._get_filtered_tasks(obj), many=True).data

    def get_predefined_tasks(self, obj):
        """Return predefined tasks from the linked stage definition blueprint."""
        if not obj.stage_definition:
            return []
        # Only include predefined tasks that existed when this StageInstance was created
        predefined = obj.stage_definition.predefined_tasks.filter(created_at__lte=obj.created_at)
        deleted_names = getattr(obj, 'deleted_predefined_tasks', []) or []
        
        return [
            {
                'id': str(pt.id),
                'name': pt.name,
                'estimated_hours': str(pt.estimated_hours) if pt.estimated_hours else None,
                'priority': pt.priority,
                'is_mandatory': pt.is_mandatory,
                'reviewer': pt.reviewer.full_name if pt.reviewer else None,
                'reviewer_id': str(pt.reviewer.id) if pt.reviewer else None,
            }
            for pt in predefined if pt.name not in deleted_names
        ]

    def get_task_summary(self, obj):
        from apps.tasks.models import TaskStatus
        tasks = self._get_filtered_tasks(obj)
        total = len(tasks)
        completed = sum(1 for t in tasks if t.status == TaskStatus.COMPLETED)
        pending = total - completed
        active = sum(1 for t in tasks if t.status == TaskStatus.IN_PROGRESS)
        overdue = sum(1 for t in tasks if getattr(t, 'is_overdue', False))
        return {
            'total': total,
            'completed': completed,
            'pending': pending,
            'active': active,
            'overdue': overdue
        }

    def get_health(self, obj):
        from django.utils import timezone
        today = timezone.now().date()
        end_date = (obj.actual_end_date if obj.status == 'completed' else today) or today
        overdue_days = 0
        status = 'on_track'
        if obj.planned_end_date and end_date > obj.planned_end_date:
            overdue_days = (end_date - obj.planned_end_date).days
            status = 'delayed'
        return {'status': status, 'overdue_days': overdue_days}

    def get_performance(self, obj):
        planned_duration = 0
        if obj.planned_start_date and obj.planned_end_date:
            planned_duration = max((obj.planned_end_date - obj.planned_start_date).days, 0)
        elif obj.stage_definition:
            planned_duration = obj.stage_definition.expected_duration_days or 0
        actual_duration = 0
        if obj.actual_start_date:
            from django.utils import timezone
            end = obj.actual_end_date or timezone.now().date()
            actual_duration = max((end - obj.actual_start_date).days, 0)
        return {
            'planned_duration': planned_duration,
            'actual_duration': actual_duration,
            'duration_variance': actual_duration - planned_duration if planned_duration else 0
        }

    def validate_owner(self, value):
        """
        Ensure the assigned stage owner belongs to the same company.
        Allows null to unassign.
        """
        if value is None:
            return value
        request = self.context.get('request')
        if request and hasattr(request, 'user') and request.user.is_authenticated:
            company = getattr(request.user, 'company', None)
            if company and str(getattr(value, 'company_id', None)) != str(company.id):
                raise serializers.ValidationError(
                    'The selected user does not belong to your organisation.'
                )
        return value

    def validate(self, attrs):
        planned_start_date = attrs.get('planned_start_date', getattr(self.instance, 'planned_start_date', None))
        planned_end_date = attrs.get('planned_end_date', getattr(self.instance, 'planned_end_date', None))
        project = attrs.get('project', getattr(self.instance, 'project', None))

        # Inherit missing stage dates from the parent project; else today on create.
        from django.utils import timezone
        today = timezone.now().date()
        if project:
            if not planned_start_date and project.planned_start_date:
                planned_start_date = project.planned_start_date
                attrs['planned_start_date'] = planned_start_date
            if not planned_end_date and project.planned_end_date:
                planned_end_date = project.planned_end_date
                attrs['planned_end_date'] = planned_end_date
        if not self.instance:
            if not planned_start_date:
                planned_start_date = today
                attrs['planned_start_date'] = planned_start_date
            if not planned_end_date:
                planned_end_date = planned_start_date
                attrs['planned_end_date'] = planned_end_date

        if planned_start_date and planned_end_date and planned_end_date < planned_start_date:
            raise serializers.ValidationError({'planned_end_date': 'Stage End Date cannot be earlier than Start Date.'})

        if project:
            if planned_start_date and project.planned_start_date and planned_start_date < project.planned_start_date:
                raise serializers.ValidationError({
                    'planned_start_date': f"Stage start date ({planned_start_date}) cannot be earlier than project start date ({project.planned_start_date})."
                })
            if planned_end_date and project.planned_end_date and planned_end_date > project.planned_end_date:
                raise serializers.ValidationError({
                    'planned_end_date': f"Stage end date ({planned_end_date}) cannot be later than project end date ({project.planned_end_date})."
                })

        return super().validate(attrs)

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        tasks = self._get_filtered_tasks(instance)
        total = len(tasks)
        if total > 0:
            total_pct = sum((t.completion_percentage or 0) for t in tasks)
            calc_pct = round(total_pct / total, 2)
            ret['completion_percentage'] = str(calc_pct)
            # Hold / cancel / skip are intentional freezes — never rewrite from task progress.
            if instance.status in (
                StageInstance.StageStatus.ON_HOLD,
                StageInstance.StageStatus.CANCELLED,
                StageInstance.StageStatus.SKIPPED,
            ):
                ret['status'] = instance.status
            else:
                relevant = [t for t in tasks if getattr(t, 'status', None) not in (TaskStatus.CANCELLED, TaskStatus.ARCHIVED)]
                completed_count = sum(1 for t in relevant if t.status == TaskStatus.COMPLETED)
                relevant_total = len(relevant)
                if relevant_total > 0 and completed_count == relevant_total and calc_pct >= 100:
                    ret['status'] = 'completed'
                elif (
                    instance.status == 'completed'
                    or (calc_pct > 0 and instance.status == 'not_started')
                    or (relevant_total > 0 and completed_count < relevant_total)
                ):
                    ret['status'] = 'in_progress'
        return ret

class TeamMemberSerializer(serializers.Serializer):
    """Lightweight user info for team member listing."""
    id = serializers.UUIDField()
    full_name = serializers.CharField()
    email = serializers.EmailField()
    role = serializers.CharField()
    department = serializers.SerializerMethodField()
    designation = serializers.SerializerMethodField()
    # source is injected at serialization time (not a model field)
    source = serializers.CharField(default='team_member', required=False)
    is_manual = serializers.BooleanField(default=True, required=False)

    def get_department(self, obj):
        if isinstance(obj, dict):
            return obj.get('department')
        return obj.department.name if obj.department else None

    def get_designation(self, obj):
        if isinstance(obj, dict):
            return obj.get('designation')
        return obj.designation.name if obj.designation else None


class StageInstanceListSerializer(serializers.ModelSerializer):
    """
    Flat stage row for project LIST responses.
    Intentionally omits nested tasks / predefined_tasks / computed task graphs.
    Detail views continue to use StageInstanceSerializer.
    """
    owner_name = serializers.SerializerMethodField()

    class Meta:
        model = StageInstance
        fields = (
            'id',
            'name',
            'status',
            'order',
            'color',
            'completion_percentage',
            'planned_start_date',
            'planned_end_date',
            'actual_start_date',
            'actual_end_date',
            'owner',
            'owner_name',
            'project',
            'stage_definition',
            'invoice_trigger',
            'description',
            'created_at',
            'updated_at',
        )
        read_only_fields = fields

    def get_owner_name(self, obj):
        return obj.owner.full_name if obj.owner else None


class StageInstanceOptionSerializer(serializers.ModelSerializer):
    """Minimal stage-instance row for dropdowns / pickers."""
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta:
        model = StageInstance
        fields = (
            'id',
            'name',
            'project',
            'project_name',
            'status',
            'planned_start_date',
            'planned_end_date',
            'owner',
        )
        read_only_fields = fields


class ProjectSerializer(serializers.ModelSerializer):
    stage_instances = StageInstanceSerializer(many=True, read_only=True)
    owner_name = serializers.SerializerMethodField()
    product_type_name = serializers.SerializerMethodField()
    workflow_name = serializers.SerializerMethodField()
    team_members_details = serializers.SerializerMethodField()
    is_archived = serializers.BooleanField(read_only=True)
    created_by_name = serializers.SerializerMethodField()
    can_edit_project = serializers.SerializerMethodField()
    access_level = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = '__all__'
        read_only_fields = ('company', 'archived_at', 'completed_at')
        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False},
            'code': {'required': False, 'allow_blank': True}
        }

    total_tasks = serializers.SerializerMethodField()
    completed_tasks = serializers.SerializerMethodField()
    overdue_tasks = serializers.SerializerMethodField()
    health_status = serializers.SerializerMethodField()
    current_stage_name = serializers.SerializerMethodField()
    next_stage_name = serializers.SerializerMethodField()
    completion_percentage = serializers.SerializerMethodField()

    def get_can_edit_project(self, obj):
        request = self.context.get('request')
        user = request.user if request else None
        if not user:
            return False
        from apps.projects.selectors import user_can_manage_project
        return user_can_manage_project(user, obj)

    def get_access_level(self, obj):
        return 'member' if self.get_can_edit_project(obj) else 'assignee'

    def _get_filtered_tasks(self, obj):
        # Implied (assignee-only) users may view all project tasks; edit is enforced
        # by task/subtask APIs and frontend view-only chrome.
        return list(obj.tasks.all())

    def get_total_tasks(self, obj):
        return len(self._get_filtered_tasks(obj))
        
    def get_completed_tasks(self, obj):
        return len([t for t in self._get_filtered_tasks(obj) if t.status == 'completed'])

    def get_overdue_tasks(self, obj):
        from django.utils import timezone
        today = timezone.localdate()
        terminal = {'completed', 'cancelled', 'archived'}
        return sum(
            1
            for t in self._get_filtered_tasks(obj)
            if getattr(t, 'status', None) not in terminal
            and getattr(t, 'due_date', None)
            and t.due_date < today
        )

    def get_health_status(self, obj):
        """Per-project health for dashboard cards (aligned with project-health report)."""
        from django.utils import timezone
        status = getattr(obj, 'status', None)
        if status in ('cancelled', 'archived'):
            return 'cancelled'
        if self.get_overdue_tasks(obj) > 0:
            return 'at_risk'
        today = timezone.localdate()
        planned_end = getattr(obj, 'planned_end_date', None)
        if planned_end and today > planned_end and status != 'completed':
            return 'delayed'
        return 'on_track'

    def get_next_stage_name(self, obj):
        """Next incomplete stage after the current in-progress stage (workflow order)."""
        stages = sorted(
            list(obj.stage_instances.all()),
            key=lambda s: (s.order or 0, str(s.id)),
        )
        if not stages:
            return None
        terminal = {'completed', 'skipped'}
        current = next((s for s in stages if s.status == 'in_progress'), None)
        if current:
            later = [
                s for s in stages
                if (s.order or 0) > (current.order or 0) and s.status not in terminal
            ]
            return later[0].name if later else None
        open_stages = [s for s in stages if s.status not in terminal]
        if len(open_stages) > 1:
            return open_stages[1].name
        return None
        
    def get_current_stage_name(self, obj):
        """
        Return one stage name that belongs exclusively to this project.

        For staff/employees, prefer a stage where they have assigned work
        (assignee / secondary / reviewer) or own the stage. Never invent a
        placeholder name like "Design".
        """
        # stage_instances is FK-scoped to this project — no cross-project bleed
        stages = list(obj.stage_instances.all())
        if not stages:
            return None

        request = self.context.get('request')
        user = request.user if request else None
        is_staff_view = (
            user
            and not getattr(user, 'is_superuser', False)
            and getattr(user, 'role', '') not in ('admin', 'ceo', 'manager')
        )

        candidate_stages = stages
        if is_staff_view:
            my_stage_ids = set()
            for t in obj.tasks.all():
                # Tasks are already project-scoped via project.tasks
                if (
                    getattr(t, 'assignee_id', None) == user.id
                    or getattr(t, 'secondary_assignee_id', None) == user.id
                    or getattr(t, 'reviewer_id', None) == user.id
                ):
                    sid = getattr(t, 'stage_instance_id', None)
                    if sid:
                        my_stage_ids.add(sid)
            employee_stages = [
                s for s in stages
                if s.id in my_stage_ids or getattr(s, 'owner_id', None) == user.id
            ]
            # Prefer employee-relevant stages; fall back to this project's stages only
            if employee_stages:
                candidate_stages = employee_stages

        # 1) Explicit DB in_progress (one per project when present)
        active = next((s for s in candidate_stages if s.status == 'in_progress'), None)
        if active:
            return active.name

        # 2) Derive when DB status lags UI: first open stage by order, prefer any with progress
        terminal = {'completed', 'skipped'}
        open_stages = sorted(
            (s for s in candidate_stages if s.status not in terminal),
            key=lambda s: (s.order or 0, str(s.id)),
        )
        if open_stages:
            with_progress = next(
                (s for s in open_stages if float(s.completion_percentage or 0) > 0),
                None,
            )
            return (with_progress or open_stages[0]).name

        # 3) All terminal — show the last stage in workflow order
        last = sorted(candidate_stages, key=lambda s: (s.order or 0, str(s.id)))[-1]
        return last.name
        
    def get_completion_percentage(self, obj):
        return str(obj.completion_percentage) if obj.completion_percentage else "0.00"

    def get_created_by_name(self, obj):
        if getattr(obj, 'created_by', None):
            return obj.created_by.full_name or obj.created_by.email
        return None

    def get_owner_name(self, obj):
        return obj.owner.full_name if obj.owner else None

    def get_product_type_name(self, obj):
        return obj.product_type.name if obj.product_type else None

    def get_workflow_name(self, obj):
        return obj.workflow_template.name if obj.workflow_template else None

    def get_team_members_details(self, obj):
        """Return all project participants: manual team members + owner + stage owners + task/subtask assignees."""
        from apps.tasks.models import Subtask

        seen_ids = set()
        result = []

        def _add(user, source, is_manual=False):
            if not user or user.id in seen_ids:
                return
            seen_ids.add(user.id)
            result.append({
                'id': user.id,
                'full_name': user.full_name or '',
                'email': user.email or '',
                'role': getattr(user, 'role', '') or '',
                'department': user.department.name if getattr(user, 'department', None) else None,
                'designation': user.designation.name if getattr(user, 'designation', None) else None,
                'source': source,
                'is_manual': is_manual,
            })

        # 1. Project Owner
        _add(obj.owner, 'Project Owner', is_manual=False)

        # 2. Manually added team members
        for m in obj.team_members.select_related('department', 'designation').all():
            _add(m, 'Team Member', is_manual=True)

        # 3. Stage owners
        for stage in obj.stage_instances.select_related('owner__department', 'owner__designation').all():
            if stage.owner:
                _add(stage.owner, f'Stage Owner ({stage.name})', is_manual=False)

        # 4. Task assignees, secondary assignees, and reviewers
        for task in obj.tasks.select_related(
            'assignee__department', 'assignee__designation',
            'secondary_assignee__department', 'secondary_assignee__designation',
            'reviewer__department', 'reviewer__designation',
        ).all():
            if task.assignee:
                _add(task.assignee, 'Task Assignee', is_manual=False)
            if task.secondary_assignee:
                _add(task.secondary_assignee, 'Task Assignee', is_manual=False)
            if task.reviewer:
                _add(task.reviewer, 'Task Reviewer', is_manual=False)

        # 5. Subtask assignees (single query; first-seen source wins via seen_ids)
        for subtask in Subtask.objects.filter(task__project=obj).select_related(
            'assignee__department', 'assignee__designation',
        ):
            if subtask.assignee:
                _add(subtask.assignee, 'Subtask Assignee', is_manual=False)

        return result

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        request = self.context.get('request')
        if request and request.user and request.user.is_authenticated and getattr(request.user, 'role', None) in [Role.EMPLOYEE, Role.COORDINATOR]:
            ret.pop('estimated_revenue', None)
            ret.pop('actual_revenue', None)
            ret.pop('billing_notes', None)
        return ret

    def validate_name(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import Project
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(Project, 'name', value, self.instance, company, 'A Project with this name already exists.')
        return value.strip() if value else value

    def validate_estimated_revenue(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("Estimated project value cannot be negative.")
        return value

    def validate_client_email(self, value: str):
        if not value:
            return value
            
        from .models import Project
        from rest_framework import serializers
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
            
        if company:
            qs = Project.objects.filter(company=company, client_email__iexact=value.strip())
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError('A Project with this client email already exists.')
        return value.strip()

    def validate_code(self, value: str):
        if not value or not value.strip():
            return value

        from .models import Project
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)

        if company:
            qs = Project.objects.filter(company=company, code__iexact=value.strip())
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError("This Project Code already exists. Please enter a unique Project Code.")
        return value.strip()

    def create(self, validated_data):
        # Default planned dates to today when omitted (bulk / API create).
        from django.utils import timezone
        today = timezone.now().date()
        if not validated_data.get('planned_start_date'):
            validated_data['planned_start_date'] = today
        if not validated_data.get('planned_end_date'):
            validated_data['planned_end_date'] = validated_data['planned_start_date']
        return super().create(validated_data)

    def validate(self, attrs):
        planned_start_date = attrs.get('planned_start_date', getattr(self.instance, 'planned_start_date', None))
        planned_end_date = attrs.get('planned_end_date', getattr(self.instance, 'planned_end_date', None))
        workflow_template = attrs.get('workflow_template', getattr(self.instance, 'workflow_template', None))

        # On create, fill missing dates before cross-field checks.
        if not self.instance:
            from django.utils import timezone
            today = timezone.now().date()
            if not planned_start_date:
                planned_start_date = today
                attrs['planned_start_date'] = today
            if not planned_end_date:
                planned_end_date = planned_start_date
                attrs['planned_end_date'] = planned_start_date

        if planned_start_date and planned_end_date:
            if planned_end_date < planned_start_date:
                raise serializers.ValidationError({'planned_end_date': 'Project End Date cannot be earlier than Start Date.'})

        if self.instance:
            if planned_start_date:
                for stage in self.instance.stage_instances.all():
                    if stage.planned_start_date and planned_start_date > stage.planned_start_date:
                        raise serializers.ValidationError({
                            'planned_start_date': f"Project Start Date ({planned_start_date}) cannot be after Stage '{stage.name}' Start Date ({stage.planned_start_date})."
                        })
                for task in self.instance.tasks.all():
                    if task.planned_start_date and planned_start_date > task.planned_start_date:
                        raise serializers.ValidationError({
                            'planned_start_date': f"Project Start Date ({planned_start_date}) cannot be after Task '{task.title}' Start Date ({task.planned_start_date})."
                        })

            if planned_end_date:
                for stage in self.instance.stage_instances.all():
                    if stage.planned_end_date and planned_end_date < stage.planned_end_date:
                        raise serializers.ValidationError({
                            'planned_end_date': f"Project End Date ({planned_end_date}) cannot be before Stage '{stage.name}' End Date ({stage.planned_end_date})."
                        })
                for task in self.instance.tasks.all():
                    if task.due_date and planned_end_date < task.due_date:
                        raise serializers.ValidationError({
                            'planned_end_date': f"Project End Date ({planned_end_date}) cannot be before Task '{task.title}' Due Date ({task.due_date})."
                        })

        return super().validate(attrs)


class ProjectOptionSerializer(serializers.ModelSerializer):
    """Minimal project row for dropdowns / filters / pickers."""

    class Meta:
        model = Project
        fields = (
            'id',
            'name',
            'code',
            'status',
            'planned_start_date',
            'planned_end_date',
            'client_name',
            'owner',
        )
        read_only_fields = fields


class ProjectListSerializer(serializers.ModelSerializer):
    """
    Lean list/card serializer for projects-list.
    Default payload has no nested stage_instances or team_members_details.
    Opt-in via serializer context: include_stages, include_team.
    Counts come from queryset annotations when present.
    """
    owner_name = serializers.SerializerMethodField()
    product_type_name = serializers.SerializerMethodField()
    workflow_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    is_archived = serializers.BooleanField(read_only=True)
    total_tasks = serializers.SerializerMethodField()
    completed_tasks = serializers.SerializerMethodField()
    overdue_tasks = serializers.SerializerMethodField()
    health_status = serializers.SerializerMethodField()
    current_stage_name = serializers.SerializerMethodField()
    next_stage_name = serializers.SerializerMethodField()
    completion_percentage = serializers.SerializerMethodField()
    stage_instances = StageInstanceListSerializer(many=True, read_only=True)
    team_members_details = serializers.SerializerMethodField()

    class Meta:
        model = Project
        fields = (
            'id',
            'name',
            'code',
            'client_name',
            'priority',
            'status',
            'completion_percentage',
            'owner_name',
            'product_type_name',
            'workflow_name',
            'created_by_name',
            'is_archived',
            'planned_start_date',
            'planned_end_date',
            'actual_start_date',
            'actual_end_date',
            'created_at',
            'updated_at',
            'total_tasks',
            'completed_tasks',
            'overdue_tasks',
            'health_status',
            'current_stage_name',
            'next_stage_name',
            'owner',
            'product_type',
            'workflow_template',
            'created_by',
            'team_members',
            'stage_instances',
            'team_members_details',
        )
        read_only_fields = fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_stages'):
            self.fields.pop('stage_instances', None)
        if not self.context.get('include_team'):
            self.fields.pop('team_members_details', None)
            self.fields.pop('team_members', None)

    def get_owner_name(self, obj):
        return obj.owner.full_name if obj.owner else None

    def get_product_type_name(self, obj):
        return obj.product_type.name if obj.product_type else None

    def get_workflow_name(self, obj):
        return obj.workflow_template.name if obj.workflow_template else None

    def get_created_by_name(self, obj):
        if getattr(obj, 'created_by', None):
            return obj.created_by.full_name or obj.created_by.email
        return None

    def get_completion_percentage(self, obj):
        return str(obj.completion_percentage) if obj.completion_percentage else '0.00'

    def get_total_tasks(self, obj):
        return int(getattr(obj, 'annotated_total_tasks', None) or 0)

    def get_completed_tasks(self, obj):
        return int(getattr(obj, 'annotated_completed_tasks', None) or 0)

    def get_overdue_tasks(self, obj):
        return int(getattr(obj, 'annotated_overdue_tasks', None) or 0)

    def get_health_status(self, obj):
        status = getattr(obj, 'status', None)
        if status in ('cancelled', 'archived'):
            return 'cancelled'
        if self.get_overdue_tasks(obj) > 0:
            return 'at_risk'
        from django.utils import timezone
        today = timezone.localdate()
        planned_end = getattr(obj, 'planned_end_date', None)
        if planned_end and today > planned_end and status != 'completed':
            return 'delayed'
        return 'on_track'

    def _sorted_stages(self, obj):
        return sorted(
            list(obj.stage_instances.all()),
            key=lambda s: (s.order or 0, str(s.id)),
        )

    def get_current_stage_name(self, obj):
        stages = self._sorted_stages(obj)
        if not stages:
            return None
        active = next((s for s in stages if s.status == 'in_progress'), None)
        if active:
            return active.name
        terminal = {'completed', 'skipped'}
        open_stages = [s for s in stages if s.status not in terminal]
        if open_stages:
            with_progress = next(
                (s for s in open_stages if float(s.completion_percentage or 0) > 0),
                None,
            )
            return (with_progress or open_stages[0]).name
        return stages[-1].name

    def get_next_stage_name(self, obj):
        stages = self._sorted_stages(obj)
        if not stages:
            return None
        terminal = {'completed', 'skipped'}
        current = next((s for s in stages if s.status == 'in_progress'), None)
        if current:
            later = [
                s for s in stages
                if (s.order or 0) > (current.order or 0) and s.status not in terminal
            ]
            return later[0].name if later else None
        open_stages = [s for s in stages if s.status not in terminal]
        if len(open_stages) > 1:
            return open_stages[1].name
        return None

    def get_team_members_details(self, obj):
        """Lean team payload for export: owner + M2M members + stage owners."""
        if not self.context.get('include_team'):
            return []
        seen_ids = set()
        result = []

        def _add(user, source, is_manual=False):
            if not user or user.id in seen_ids:
                return
            seen_ids.add(user.id)
            result.append({
                'id': user.id,
                'full_name': user.full_name or '',
                'email': user.email or '',
                'role': getattr(user, 'role', '') or '',
                'department': user.department.name if getattr(user, 'department', None) else None,
                'designation': user.designation.name if getattr(user, 'designation', None) else None,
                'source': source,
                'is_manual': is_manual,
            })

        _add(obj.owner, 'Project Owner', is_manual=False)
        for m in obj.team_members.all():
            _add(m, 'Team Member', is_manual=True)
        for stage in obj.stage_instances.all():
            if stage.owner:
                _add(stage.owner, f'Stage Owner ({stage.name})', is_manual=False)
        return result
