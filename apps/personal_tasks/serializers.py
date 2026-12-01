from rest_framework import serializers
from .models import PersonalTask
from apps.tasks.serializers import RecurrenceRuleSerializer
from apps.tasks.models import RecurrenceRule

class PersonalTaskSerializer(serializers.ModelSerializer):
    recurrence_rule = RecurrenceRuleSerializer(required=False, allow_null=True)

    class Meta:
        model = PersonalTask
        fields = (
            'id', 'user', 'title', 'notes', 'priority', 'due_date',
            'is_completed', 'completed_at', 'is_recurring', 'recurrence_rule',
            'parent_series_id', 'occurrence_number', 'order',
            'created_at', 'updated_at',
        )
        read_only_fields = ('user',)
        extra_kwargs = {
            'title': {'required': True, 'allow_blank': False}
        }


class PersonalTaskListSerializer(PersonalTaskSerializer):
    """Lean personal-task LIST: omit recurrence_rule unless include_recurrence."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_recurrence'):
            self.fields.pop('recurrence_rule', None)


    def create(self, validated_data):
        from apps.personal_tasks.services import initialise_personal_series
        recurrence_data = validated_data.pop('recurrence_rule', None)
        task = super().create(validated_data)
        if recurrence_data and task.is_recurring:
            rule = RecurrenceRule.objects.create(**recurrence_data)
            task.recurrence_rule = rule
            task.save(update_fields=['recurrence_rule'])
        # Initialise the recurring series so Celery can pick it up immediately
        if task.is_recurring and task.recurrence_rule:
            initialise_personal_series(task)
        return task

    def update(self, instance, validated_data):
        from apps.personal_tasks.services import initialise_personal_series
        recurrence_data = validated_data.pop('recurrence_rule', None)
        instance = super().update(instance, validated_data)

        if recurrence_data is not None and instance.is_recurring:
            if instance.recurrence_rule:
                for attr, value in recurrence_data.items():
                    setattr(instance.recurrence_rule, attr, value)
                instance.recurrence_rule.save()
            else:
                rule = RecurrenceRule.objects.create(**recurrence_data)
                instance.recurrence_rule = rule
                instance.save(update_fields=['recurrence_rule'])
        elif not instance.is_recurring and instance.recurrence_rule:
            instance.recurrence_rule.delete()
            instance.recurrence_rule = None
            instance.save(update_fields=['recurrence_rule'])

        # Ensure series is initialised if recurring was just enabled
        if instance.is_recurring and instance.recurrence_rule:
            initialise_personal_series(instance)

        return instance

    def validate_title(self, value: str):
        if value is None:
            raise serializers.ValidationError("Title is required.")
        title = value.strip()
        if not title:
            raise serializers.ValidationError("Title cannot be empty or blank.")

        qs = PersonalTask.objects.filter(title__iexact=title)
        if hasattr(PersonalTask, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A personal task with this title already exists.")
        return title

