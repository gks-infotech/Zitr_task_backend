from rest_framework import serializers
from .models import Task, Subtask, RecurrenceRule, TaskChecklist, TaskChecklistItem
from .services import generate_recurring_tasks, initialise_series

class RecurrenceRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecurrenceRule
        fields = '__all__'
        
    def validate_days_of_month(self, value):
        if value is not None:
            if not isinstance(value, list):
                raise serializers.ValidationError("Must be a list of integers.")
            for day in value:
                if not isinstance(day, int) or day < 1 or day > 31:
                    raise serializers.ValidationError("Days must be integers between 1 and 31.")
        return value

class SubtaskSerializer(serializers.ModelSerializer):
    def validate_estimated_hours(self, value):
        from zitrflow_backend.validators import validate_non_negative_hours
        return validate_non_negative_hours(value, 'Estimated hours')

    recurrence_rule = RecurrenceRuleSerializer(required=False, allow_null=True)
    project = serializers.SerializerMethodField()
    project_name = serializers.CharField(source='project.name', read_only=True)
    task_title = serializers.CharField(source='task.title', read_only=True)
    stage = serializers.SerializerMethodField()
    assignee_name = serializers.SerializerMethodField()
    assignee_initials = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    completed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Subtask
        fields = '__all__'
        read_only_fields = (
            'company', 'total_actual_hours', 'reschedule_count',
            'completed_by', 'completion_date', 'created_by', 'last_updated_by'
        )
        extra_kwargs = {
            'title': {'required': True, 'allow_blank': False},
            'subtask_code': {
                'error_messages': {
                    'unique': 'A subtask with this subtask code already exists.',
                }
            }
        }

    def get_project(self, obj):
        return obj.project.id if obj.project else None

    def get_stage(self, obj):
        return obj.stage.id if obj.stage else None

    def get_assignee_name(self, obj):
        return obj.assignee.full_name if obj.assignee else None

    def get_assignee_initials(self, obj):
        if obj.assignee:
            return ''.join([part[0] for part in obj.assignee.full_name.split() if part]).upper()[:2]
        return ''

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.full_name or obj.created_by.email or 'Unknown'
        return 'System'

    def get_completed_by_name(self, obj):
        if obj.completed_by:
            return obj.completed_by.full_name or obj.completed_by.email or 'Unknown'
        return None

    def validate(self, attrs):
        status = attrs.get('status', self.instance.status if self.instance else 'created')
        planned_start_date = attrs.get(
            'planned_start_date',
            self.instance.planned_start_date if self.instance else None,
        )
        due_date = attrs.get('due_date', self.instance.due_date if self.instance else None)
        reschedule_date = attrs.get(
            'reschedule_date',
            self.instance.reschedule_date if self.instance else None,
        )
        task = attrs.get('task', self.instance.task if self.instance else None)
        effective_end = reschedule_date or due_date

        parent_start = getattr(task, 'planned_start_date', None) if task else None
        parent_end = getattr(task, 'due_date', None) if task else None

        # Parent-boundary + sequence checks (mirror frontend validateSubtaskDates)
        if planned_start_date and parent_start and planned_start_date < parent_start:
            raise serializers.ValidationError({
                'planned_start_date': "Subtask start date cannot be before the parent task's start date."
            })
        if planned_start_date and parent_end and planned_start_date > parent_end:
            raise serializers.ValidationError({
                'planned_start_date': "Subtask start date cannot be before the parent task's start date."
            })
        if due_date and parent_end and due_date > parent_end:
            raise serializers.ValidationError({
                'due_date': "Subtask end date cannot be after the parent task's end date."
            })
        if due_date and parent_start and due_date < parent_start:
            raise serializers.ValidationError({
                'due_date': "Subtask end date cannot be after the parent task's end date."
            })
        if planned_start_date and due_date and due_date < planned_start_date:
            raise serializers.ValidationError({
                'due_date': 'End date cannot be earlier than the start date.'
            })
        if reschedule_date:
            if parent_end and reschedule_date > parent_end:
                raise serializers.ValidationError({
                    'reschedule_date': "Subtask end date cannot be after the parent task's end date."
                })
            if parent_start and reschedule_date < parent_start:
                raise serializers.ValidationError({
                    'reschedule_date': "Subtask end date cannot be after the parent task's end date."
                })
            if planned_start_date and reschedule_date < planned_start_date:
                raise serializers.ValidationError({
                    'reschedule_date': 'End date cannot be earlier than the start date.'
                })
        elif effective_end and planned_start_date and effective_end < planned_start_date:
            raise serializers.ValidationError({
                'due_date': 'End date cannot be earlier than the start date.'
            })

        completion_percentage = attrs.get('completion_percentage', self.instance.completion_percentage if self.instance else 0)
        
        if status not in ['completed', 'under_review'] and completion_percentage == 100:
            raise serializers.ValidationError({'completion_percentage': 'Task cannot have 100% completion unless status is Completed or Under Review.'})
            
        if status == 'completed' and completion_percentage != 100:
            raise serializers.ValidationError({'status': 'Status can only be Completed if completion percentage is 100.'})

        if status == 'on_hold' and not attrs.get('on_hold_reason', getattr(self.instance, 'on_hold_reason', None)):
            raise serializers.ValidationError({'on_hold_reason': 'On Hold Reason is required when subtask is on hold.'})
            
        if status == 'blocked' and not attrs.get('blocked_reason', getattr(self.instance, 'blocked_reason', '')):
            if not attrs.get('blocked_reason_code', getattr(self.instance, 'blocked_reason_code', None)):
                raise serializers.ValidationError({'blocked_reason': 'Blocked Reason is required when subtask is blocked.'})
            
        if status == 'cancelled' and not attrs.get('cancellation_reason', getattr(self.instance, 'cancellation_reason', '')):
            raise serializers.ValidationError({'cancellation_reason': 'Cancellation Reason is required when cancelling.'})

        request = self.context.get('request')
        if request is not None:
            from apps.users.user_access_sync import assert_user_allowed_for_active_branch
            if not self.instance or 'assignee' in attrs:
                assert_user_allowed_for_active_branch(
                    attrs.get('assignee'), request, field_label='Assignee',
                )

        # Reschedule comment when due/reschedule date changes
        new_due_date = attrs.get('due_date')
        new_reschedule_date = attrs.get('reschedule_date')
        status_val = attrs.get('status', getattr(self.instance, 'status', '')) if self.instance else attrs.get('status')

        is_changing_due = self.instance and new_due_date and self.instance.due_date and new_due_date != self.instance.due_date
        is_changing_reschedule = self.instance and new_reschedule_date and (
            new_reschedule_date != getattr(self.instance, 'reschedule_date', None) or
            new_reschedule_date != self.instance.due_date
        )

        if (is_changing_due or is_changing_reschedule) and status_val != 'completed':
            reschedule_comment = attrs.get('reschedule_comment', getattr(self.instance, 'reschedule_comment', ''))
            if not reschedule_comment or (self.instance and reschedule_comment == getattr(self.instance, 'reschedule_comment', '')):
                if 'reschedule_comment' not in attrs or not attrs.get('reschedule_comment'):
                    raise serializers.ValidationError({
                        'reschedule_comment': 'A new reschedule comment is required when providing a new reschedule date.'
                    })

        return attrs

    def create(self, validated_data):
        recurrence_data = validated_data.pop('recurrence_rule', None)
        subtask = super().create(validated_data)
        if recurrence_data and subtask.is_recurring:
            rule = RecurrenceRule.objects.create(**recurrence_data)
            subtask.recurrence_rule = rule
            subtask.save()
        return subtask

    def update(self, instance, validated_data):
        recurrence_data = validated_data.pop('recurrence_rule', None)
        
        new_due_date = validated_data.get('due_date')
        new_reschedule_date = validated_data.get('reschedule_date')
        status_val = validated_data.get('status', getattr(instance, 'status', ''))
        
        is_rescheduled = False
        target_due_date = None
        if new_reschedule_date and status_val != 'completed':
            if new_reschedule_date != instance.due_date or new_reschedule_date != getattr(instance, 'reschedule_date', None):
                is_rescheduled = True
                target_due_date = new_reschedule_date
        elif new_due_date and instance.due_date and new_due_date != instance.due_date and status_val != 'completed':
            is_rescheduled = True
            target_due_date = new_due_date

        if is_rescheduled and target_due_date:
            if not instance.original_due_date:
                validated_data['original_due_date'] = instance.due_date
            validated_data['due_date'] = target_due_date
            validated_data['reschedule_date'] = target_due_date
            validated_data['reschedule_count'] = (instance.reschedule_count or 0) + 1

        instance = super().update(instance, validated_data)
        
        if recurrence_data is not None and instance.is_recurring:
            if instance.recurrence_rule:
                for attr, value in recurrence_data.items():
                    setattr(instance.recurrence_rule, attr, value)
                instance.recurrence_rule.save()
            else:
                rule = RecurrenceRule.objects.create(**recurrence_data)
                instance.recurrence_rule = rule
                instance.save()
        elif not instance.is_recurring and instance.recurrence_rule:
            instance.recurrence_rule.delete()
            instance.recurrence_rule = None
            instance.save()

        return instance

    def validate_title(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import Subtask
        # On edit: skip the uniqueness check if the title hasn't changed from the existing instance
        if self.instance and self.instance.title and \
                value.strip().lower() == self.instance.title.strip().lower():
            return value.strip() if value else value
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(Subtask, 'title', value, self.instance, company, 'A Subtask with this title already exists.')
        return value.strip() if value else value

class TaskChecklistItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskChecklistItem
        fields = (
            'id', 'company', 'task_checklist', 'content', 'is_completed',
            'completed_by', 'completed_at', 'order', 'created_at', 'updated_at',
        )
        read_only_fields = ('company', 'completed_by', 'completed_at')

class TaskChecklistSerializer(serializers.ModelSerializer):
    items = TaskChecklistItemSerializer(many=True, read_only=True)
    
    class Meta:
        model = TaskChecklist
        fields = (
            'id', 'company', 'task', 'template', 'name', 'is_mandatory',
            'items', 'created_at', 'updated_at',
        )
        read_only_fields = ('company',)

        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }


class TaskChecklistListSerializer(TaskChecklistSerializer):
    """Lean checklist LIST: summary rows without nested items unless include_items."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_items'):
            self.fields.pop('items', None)


    def validate_name(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import TaskChecklist
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(TaskChecklist, 'name', value, self.instance, company, 'A Task Checklist with this name already exists.')
        return value.strip() if value else value


class TaskChecklistSummarySerializer(serializers.ModelSerializer):
    """Checklist row for task LIST — id/name only so .length still works; no nested items."""

    class Meta:
        model = TaskChecklist
        fields = ('id', 'name', 'task')
        read_only_fields = fields


class TaskSerializer(serializers.ModelSerializer):
    def validate_estimated_hours(self, value):
        from zitrflow_backend.validators import validate_non_negative_hours
        return validate_non_negative_hours(value, 'Estimated hours')

    def validate_recommended_hours(self, value):
        from zitrflow_backend.validators import validate_non_negative_hours
        return validate_non_negative_hours(value, 'Recommended hours')

    subtasks = SubtaskSerializer(many=True, read_only=True)
    checklists = TaskChecklistSerializer(many=True, read_only=True)
    recurrence_rule = RecurrenceRuleSerializer(required=False, allow_null=True)
    project_name = serializers.CharField(source='project.name', read_only=True)
    project_status = serializers.CharField(source='project.status', read_only=True, default=None)
    project_planned_start_date = serializers.DateField(source='project.planned_start_date', read_only=True)
    project_planned_end_date = serializers.DateField(source='project.planned_end_date', read_only=True)
    stage_name = serializers.CharField(source='stage_instance.name', read_only=True)
    assignee_name = serializers.SerializerMethodField()
    assignee_initials = serializers.SerializerMethodField()
    reviewer_name = serializers.SerializerMethodField()
    reviewer_initials = serializers.SerializerMethodField()
    secondary_assignee_name = serializers.SerializerMethodField()
    secondary_assignee_initials = serializers.SerializerMethodField()
    comments_count = serializers.SerializerMethodField()
    time_logs_count = serializers.SerializerMethodField()
    assignee_department = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    completed_by_name = serializers.SerializerMethodField()
    project_owner_id = serializers.SerializerMethodField()
    stage_owner_id = serializers.SerializerMethodField()
    can_modify_task = serializers.SerializerMethodField()
    can_edit_task = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = '__all__'
        read_only_fields = (
            'company', 'total_actual_hours', 'task_time_hours',
            'revision_time_hours', 'reschedule_count', 'revision_count',
            'completed_by', 'completion_date', 'reviewed_by', 'review_date',
            'cancelled_by', 'created_by', 'last_updated_by'
        )
        extra_kwargs = {
            'task_code': {
                'error_messages': {
                    'unique': 'A task with this task code already exists.',
                }
            },
            'project': {'required': False, 'allow_null': True},
        }

    def validate_title(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import Task
        # On edit: skip the uniqueness check if the title hasn't changed from the existing instance
        if self.instance and self.instance.title and \
                value.strip().lower() == self.instance.title.strip().lower():
            return value.strip() if value else value
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(Task, 'title', value, self.instance, company, 'A Task with this title already exists.')
        return value.strip() if value else value


    def validate_status(self, value):
        if self.instance:
            current_status = self.instance.status
            if current_status == 'completed' and value == 'in_progress':
                raise serializers.ValidationError("Completed tasks cannot be moved back to In Progress.")
            if current_status == 'cancelled' and value == 'completed':
                raise serializers.ValidationError("Cancelled tasks cannot be marked as Completed.")
            if current_status == 'completed' and value in ['created', 'draft']:
                raise serializers.ValidationError("Completed tasks cannot be moved back to Draft/Created.")
        return value

    def validate_completion_percentage(self, value):
        if value is not None and (value < 0 or value > 100):
            raise serializers.ValidationError("Completion percentage must be between 0 and 100.")
        return value

    def get_assignee_name(self, obj):
        return obj.assignee.full_name if obj.assignee else None

    def get_assignee_initials(self, obj):
        if obj.assignee:
            return ''.join([part[0] for part in obj.assignee.full_name.split() if part]).upper()[:2]
        return ''

    def get_reviewer_name(self, obj):
        return obj.reviewer.full_name if obj.reviewer else None

    def get_reviewer_initials(self, obj):
        if obj.reviewer and obj.reviewer.full_name:
            return ''.join([part[0] for part in obj.reviewer.full_name.split() if part]).upper()[:2]
        return ''

    def get_secondary_assignee_name(self, obj):
        return obj.secondary_assignee.full_name if obj.secondary_assignee else None

    def get_secondary_assignee_initials(self, obj):
        if obj.secondary_assignee and obj.secondary_assignee.full_name:
            return ''.join(
                [part[0] for part in obj.secondary_assignee.full_name.split() if part]
            ).upper()[:2]
        return ''

    def get_assignee_department(self, obj):
        if obj.assignee and obj.assignee.department:
            return obj.assignee.department.name

    def get_project_owner_id(self, obj):
        project = getattr(obj, 'project', None)
        owner_id = getattr(project, 'owner_id', None) if project is not None else None
        return str(owner_id) if owner_id else None

    def get_stage_owner_id(self, obj):
        stage = getattr(obj, 'stage_instance', None)
        owner_id = getattr(stage, 'owner_id', None) if stage is not None else None
        return str(owner_id) if owner_id else None

    def _compute_can_edit_task(self, obj) -> bool:
        from apps.projects.selectors import user_can_modify_task
        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        return user_can_modify_task(user, obj)

    def get_can_modify_task(self, obj):
        return self._compute_can_edit_task(obj)

    def get_can_edit_task(self, obj):
        return self._compute_can_edit_task(obj)

    def get_can_edit(self, obj):
        return self._compute_can_edit_task(obj)

    def get_created_by_name(self, obj):
        if obj.created_by:
            return getattr(obj.created_by, 'full_name', None) or getattr(obj.created_by, 'username', 'Unknown')
        return 'System'

    def get_completed_by_name(self, obj):
        if obj.completed_by:
            return getattr(obj.completed_by, 'full_name', None) or getattr(obj.completed_by, 'username', 'Unknown')
        return None

    def get_comments_count(self, obj):
        from apps.comments.models import Comment
        from django.contrib.contenttypes.models import ContentType
        try:
            ct = ContentType.objects.get_for_model(obj)
            return Comment.objects.filter(content_type=ct, object_id=obj.id).count()
        except:
            return 0

    def get_time_logs_count(self, obj):
        from apps.time_logs.models import TimeLog
        from django.contrib.contenttypes.models import ContentType
        try:
            ct = ContentType.objects.get_for_model(obj)
            return TimeLog.objects.filter(content_type=ct, object_id=obj.id).count()
        except:
            return 0

    def validate(self, attrs):
        # Merge attrs with existing instance data to get full state
        is_partial = self.partial  # True when called from PATCH
        status = attrs.get('status', self.instance.status if self.instance else 'created')
        planned_start_date = attrs.get('planned_start_date', self.instance.planned_start_date if self.instance else None)
        due_date = attrs.get('due_date', self.instance.due_date if self.instance else None)
        project = attrs.get('project', self.instance.project if self.instance else None)
        stage_instance = attrs.get('stage_instance', self.instance.stage_instance if self.instance else None)

        if 'assignee' in attrs or 'secondary_assignee' in attrs:
            assignee = attrs.get('assignee', self.instance.assignee if self.instance else None)
            secondary = attrs.get('secondary_assignee', self.instance.secondary_assignee if self.instance else None)
            same_email = bool(
                assignee and secondary and assignee.email and secondary.email
                and assignee.email.strip().lower() == secondary.email.strip().lower()
            )
            if assignee and secondary and (assignee == secondary or same_email):
                raise serializers.ValidationError({'secondary_assignee': 'Secondary Assignee cannot be the same as the Primary Assignee.'})

        if not is_partial:
            from datetime import date as date_cls
            today = date_cls.today()
            if not planned_start_date:
                planned_start_date = (
                    (project.planned_start_date if project and project.planned_start_date else None)
                    or (stage_instance.planned_start_date if stage_instance and stage_instance.planned_start_date else None)
                    or today
                )
                attrs['planned_start_date'] = planned_start_date
            if not due_date:
                due_date = (
                    (project.planned_end_date if project and project.planned_end_date else None)
                    or (stage_instance.planned_end_date if stage_instance and stage_instance.planned_end_date else None)
                    or planned_start_date
                    or today
                )
                attrs['due_date'] = due_date

        if due_date and planned_start_date and due_date < planned_start_date:
            raise serializers.ValidationError({'due_date': 'Due Date cannot be earlier than Planned Start Date.'})

        task_type = attrs.get('task_type', self.instance.task_type if self.instance else 'ad_hoc')
        is_additional = attrs.get('is_additional', getattr(self.instance, 'is_additional', False)) or task_type == 'additional' or (project and project.status == 'completed')
        is_recurring = attrs.get('is_recurring', getattr(self.instance, 'is_recurring', False))

        if project:
            if planned_start_date and project.planned_start_date and planned_start_date < project.planned_start_date:
                formatted_date = project.planned_start_date.strftime("%Y-%m-%d")
                raise serializers.ValidationError({'planned_start_date': f'Task planned start date cannot be earlier than project start date ({formatted_date}).'})
            if not is_additional and not is_recurring:
                if due_date and project.planned_end_date and due_date > project.planned_end_date:
                    formatted_date = project.planned_end_date.strftime("%Y-%m-%d")
                    raise serializers.ValidationError({'due_date': f'Task due date cannot be later than project end date ({formatted_date}).'})

        if stage_instance:
            if planned_start_date and stage_instance.planned_start_date and planned_start_date < stage_instance.planned_start_date:
                formatted_date = stage_instance.planned_start_date.strftime("%Y-%m-%d")
                raise serializers.ValidationError({'planned_start_date': f"Task planned start date cannot be earlier than stage '{stage_instance.name}' start date ({formatted_date})."})
            if not is_additional and not is_recurring:
                if due_date and stage_instance.planned_end_date and due_date > stage_instance.planned_end_date:
                    formatted_date = stage_instance.planned_end_date.strftime("%Y-%m-%d")
                    raise serializers.ValidationError({'due_date': f"Task due date cannot be later than stage '{stage_instance.name}' end date ({formatted_date})."})

        if project and project.work_model == 'workflow_based' and task_type == 'predefined':
            if not stage_instance:
                raise serializers.ValidationError({'stage_instance': 'Stage is required for predefined tasks in workflow-driven projects.'})
                
        completion_percentage = attrs.get('completion_percentage', self.instance.completion_percentage if self.instance else 0)
        
        if status not in ['completed', 'under_review'] and completion_percentage == 100:
            raise serializers.ValidationError({'completion_percentage': 'Task cannot have 100% completion unless status is Completed or Under Review.'})
            
        if status == 'completed' and completion_percentage != 100:
            raise serializers.ValidationError({'status': 'Status can only be Completed if completion percentage is 100.'})

        if status == 'on_hold' and not attrs.get('on_hold_reason', getattr(self.instance, 'on_hold_reason', None)):
            raise serializers.ValidationError({'on_hold_reason': 'On Hold Reason is required when task is on hold.'})
            
        if status == 'blocked' and not attrs.get('blocked_reason', getattr(self.instance, 'blocked_reason', '')):
            if not attrs.get('blocked_reason_code', getattr(self.instance, 'blocked_reason_code', None)):
                raise serializers.ValidationError({'blocked_reason': 'Blocked Reason is required when task is blocked.'})
            
        if status == 'revision_needed' and not attrs.get('revision_notes', getattr(self.instance, 'revision_notes', '')):
            raise serializers.ValidationError({'revision_notes': 'Revision Notes are required when a revision is needed.'})
            
        if status == 'cancelled' and not attrs.get('cancellation_reason', getattr(self.instance, 'cancellation_reason', '')):
            raise serializers.ValidationError({'cancellation_reason': 'Cancellation Reason is required when cancelling.'})

        request = self.context.get('request')
        if request is not None:
            from apps.users.user_access_sync import assert_user_allowed_for_active_branch
            for field, label in (
                ('assignee', 'Primary assignee'),
                ('secondary_assignee', 'Secondary assignee'),
                ('reviewer', 'Reviewer'),
            ):
                if self.instance and field not in attrs:
                    continue
                assert_user_allowed_for_active_branch(
                    attrs.get(field), request, field_label=label,
                )

        new_due_date = attrs.get('due_date')
        new_reschedule_date = attrs.get('reschedule_date')
        
        is_changing_due = self.instance and new_due_date and self.instance.due_date and new_due_date != self.instance.due_date
        is_changing_reschedule = self.instance and new_reschedule_date and (
            new_reschedule_date != getattr(self.instance, 'reschedule_date', None) or
            new_reschedule_date != self.instance.due_date
        )
        
        if (is_changing_due or is_changing_reschedule) and status != 'completed':
            reschedule_comment = attrs.get('reschedule_comment', getattr(self.instance, 'reschedule_comment', ''))
            if not reschedule_comment or (self.instance and reschedule_comment == getattr(self.instance, 'reschedule_comment', '')):
                if 'reschedule_comment' not in attrs or not attrs.get('reschedule_comment'):
                    raise serializers.ValidationError({'reschedule_comment': 'A new reschedule comment is required when providing a new reschedule date.'})

        return super().validate(attrs)

    def create(self, validated_data):
        recurrence_data = validated_data.pop('recurrence_rule', None)
        project = validated_data.get('project')
        
        was_completed = project and project.status == 'completed'
        if was_completed or validated_data.get('is_additional'):
            validated_data['is_additional'] = True
            validated_data['task_type'] = 'additional'
            
        task = super().create(validated_data)
        
        if was_completed:
            project.status = 'in_progress'
            project.save()
            try:
                from apps.activity_log.models import ActivityLog
                request = self.context.get('request')
                user = request.user if request and hasattr(request, 'user') else None
                ActivityLog.objects.create(
                    company=project.company,
                    user=user,
                    action='project_reopened_additional_task',
                    details=f"Project '{project.name}' status automatically set to In Progress upon adding additional task '{task.title}'",
                    content_object=project,
                )
            except Exception:
                pass

        if recurrence_data and task.is_recurring:
            rule = RecurrenceRule.objects.create(**recurrence_data)
            task.recurrence_rule = rule
            task.save()
            initialise_series(task)
        return task

    def update(self, instance, validated_data):
        recurrence_data = validated_data.pop('recurrence_rule', None)
        
        new_due_date = validated_data.get('due_date')
        new_reschedule_date = validated_data.get('reschedule_date')
        status_val = validated_data.get('status', getattr(instance, 'status', ''))
        
        is_rescheduled = False
        target_due_date = None
        if new_reschedule_date and status_val != 'completed':
            if new_reschedule_date != instance.due_date or new_reschedule_date != getattr(instance, 'reschedule_date', None):
                is_rescheduled = True
                target_due_date = new_reschedule_date
        elif new_due_date and instance.due_date and new_due_date != instance.due_date and status_val != 'completed':
            is_rescheduled = True
            target_due_date = new_due_date

        if is_rescheduled and target_due_date:
            if not instance.original_due_date:
                validated_data['original_due_date'] = instance.due_date
            validated_data['due_date'] = target_due_date
            validated_data['reschedule_date'] = target_due_date
            validated_data['reschedule_count'] = (instance.reschedule_count or 0) + 1

        instance = super().update(instance, validated_data)

        if recurrence_data is not None and instance.is_recurring:
            if instance.recurrence_rule:
                for attr, value in recurrence_data.items():
                    setattr(instance.recurrence_rule, attr, value)
                instance.recurrence_rule.save()
            else:
                rule = RecurrenceRule.objects.create(**recurrence_data)
                instance.recurrence_rule = rule
                instance.save()
            # Ensure series is initialised; beat task handles future occurrences.
            initialise_series(instance)
        elif not instance.is_recurring and instance.recurrence_rule:
            instance.recurrence_rule.delete()
            instance.recurrence_rule = None
            instance.save()

        return instance


class TaskOptionSerializer(serializers.ModelSerializer):
    """Minimal task row for dropdowns / pickers (includes dates for subtask bounds)."""
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta:
        model = Task
        fields = (
            'id',
            'title',
            'task_code',
            'project',
            'project_name',
            'status',
            'planned_start_date',
            'due_date',
        )
        read_only_fields = fields


class TaskListSerializer(TaskSerializer):
    """
    Lean task LIST payload: no nested subtasks by default; checklist summary only.
    Opt-in nested subtasks via context include_subtasks=true.
    Count fields prefer queryset annotations when present.
    """
    checklists = TaskChecklistSummarySerializer(many=True, read_only=True)
    checklist_count = serializers.SerializerMethodField()
    subtask_count = serializers.SerializerMethodField()
    incomplete_subtask_count = serializers.SerializerMethodField()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_subtasks'):
            self.fields.pop('subtasks', None)

    def get_comments_count(self, obj):
        if hasattr(obj, 'annotated_comments_count'):
            return int(obj.annotated_comments_count or 0)
        return super().get_comments_count(obj)

    def get_time_logs_count(self, obj):
        if hasattr(obj, 'annotated_time_logs_count'):
            return int(obj.annotated_time_logs_count or 0)
        return super().get_time_logs_count(obj)

    def get_checklist_count(self, obj):
        if hasattr(obj, 'annotated_checklist_count'):
            return int(obj.annotated_checklist_count or 0)
        try:
            return obj.checklists.count()
        except Exception:
            return 0

    def get_subtask_count(self, obj):
        if hasattr(obj, 'annotated_subtask_count'):
            return int(obj.annotated_subtask_count or 0)
        try:
            return obj.subtasks.count()
        except Exception:
            return 0

    def get_incomplete_subtask_count(self, obj):
        if hasattr(obj, 'annotated_incomplete_subtask_count'):
            return int(obj.annotated_incomplete_subtask_count or 0)
        terminal = {'completed', 'cancelled', 'archived'}
        try:
            return sum(1 for s in obj.subtasks.all() if s.status not in terminal)
        except Exception:
            return 0


class SubtaskOptionSerializer(serializers.ModelSerializer):
    """Minimal subtask row for dropdowns / pickers."""
    task_title = serializers.CharField(source='task.title', read_only=True)
    project_name = serializers.CharField(source='project.name', read_only=True)

    class Meta:
        model = Subtask
        fields = ('id', 'title', 'subtask_code', 'task', 'task_title', 'project', 'project_name', 'status')
        read_only_fields = fields


class SubtaskListSerializer(serializers.ModelSerializer):
    """Lean subtask LIST: table columns only; omit recurrence unless include_recurrence."""
    project = serializers.SerializerMethodField()
    project_name = serializers.CharField(source='project.name', read_only=True)
    task_title = serializers.CharField(source='task.title', read_only=True)
    stage = serializers.SerializerMethodField()
    assignee_name = serializers.SerializerMethodField()
    assignee_initials = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    completed_by_name = serializers.SerializerMethodField()
    recurrence_rule = RecurrenceRuleSerializer(read_only=True)

    class Meta:
        model = Subtask
        fields = (
            'id',
            'subtask_code',
            'title',
            'status',
            'priority',
            'completion_percentage',
            'planned_start_date',
            'due_date',
            'original_due_date',
            'reschedule_date',
            'reschedule_count',
            'estimated_hours',
            'total_actual_hours',
            'task',
            'task_title',
            'project',
            'project_name',
            'stage',
            'assignee',
            'assignee_name',
            'assignee_initials',
            'created_by',
            'created_by_name',
            'completed_by',
            'completed_by_name',
            'created_at',
            'updated_at',
            'recurrence_rule',
            'is_recurring',
        )
        read_only_fields = fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_recurrence'):
            self.fields.pop('recurrence_rule', None)

    def get_project(self, obj):
        return obj.project.id if obj.project else None

    def get_stage(self, obj):
        return obj.stage.id if obj.stage else None

    def get_assignee_name(self, obj):
        return obj.assignee.full_name if obj.assignee else None

    def get_assignee_initials(self, obj):
        if obj.assignee:
            return ''.join([part[0] for part in obj.assignee.full_name.split() if part]).upper()[:2]
        return ''

    def get_created_by_name(self, obj):
        if obj.created_by:
            return obj.created_by.full_name or obj.created_by.email or 'Unknown'
        return 'System'

    def get_completed_by_name(self, obj):
        if obj.completed_by:
            return obj.completed_by.full_name or obj.completed_by.email or 'Unknown'
        return None
