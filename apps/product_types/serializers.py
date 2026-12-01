from rest_framework import serializers
from .models import (
    ProductType, WorkflowTemplate, StageDefinition, StatusReason,
    ProductFollowUpType, ChecklistRepository, PredefinedTask, ChecklistTemplateItem, WorkflowStage,
)


class PredefinedTaskSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    reviewer_name = serializers.CharField(source='reviewer.full_name', read_only=True)

    class Meta:
        model = PredefinedTask
        fields = [
            'id', 'stage', 'name', 'estimated_hours', 'priority', 'reviewer', 'reviewer_name',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'created_by', 'last_modified_by']


        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def validate_estimated_hours(self, value):
        from zitrflow_backend.validators import validate_non_negative_hours
        return validate_non_negative_hours(value, 'Estimated hours')

    def validate_name(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import PredefinedTask
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        
        instance = self.instance
        if not instance and hasattr(self, 'initial_data') and isinstance(self.initial_data, dict) and self.initial_data.get('id'):
            instance = PredefinedTask.objects.filter(id=self.initial_data.get('id')).first()
            
        if not company and instance:
            company = getattr(instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(PredefinedTask, 'name', value, instance, company, 'A Predefined Task with this name already exists.')
        return value.strip() if value else value

class PredefinedTaskInlineSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    
    class Meta:
        model = PredefinedTask
        fields = ['id', 'name', 'estimated_hours', 'priority', 'is_mandatory']

        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def validate_estimated_hours(self, value):
        from zitrflow_backend.validators import validate_non_negative_hours
        return validate_non_negative_hours(value, 'Estimated hours')

    def validate(self, attrs):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import PredefinedTask
        import rest_framework.serializers as serializers
        
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        
        value = attrs.get('name')
        if value:
            instance = self.instance
            if not instance and attrs.get('id'):
                instance = PredefinedTask.objects.filter(id=attrs.get('id')).first()
            if not company and instance:
                company = getattr(instance, 'company', None)
            if company:
                try:
                    validate_unique_name_ignore_space_case(PredefinedTask, 'name', value, instance, company, 'A Predefined Task with this name already exists.')
                except serializers.ValidationError as e:
                    raise serializers.ValidationError({'name': e.detail})
            attrs['name'] = value.strip()
        
        return attrs

class StageDefinitionSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    predefined_tasks = PredefinedTaskInlineSerializer(many=True, required=False)
    predefined_task_count = serializers.SerializerMethodField()
    workflow = serializers.PrimaryKeyRelatedField(
        queryset=WorkflowTemplate.objects.all(),
        required=False,
        write_only=True
    )
    workflows = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=WorkflowTemplate.objects.all(),
        required=False,
        write_only=True
    )

    class Meta:
        model = StageDefinition
        fields = [
            'id', 'name', 'code', 'order', 'description', 'predecessor_stage',
            'expected_duration_days', 'invoice_trigger', 'invoice_percentage', 'deliverable',
            'client_approval_required', 'linked_checklist', 'color', 'is_active',
            'predefined_tasks', 'predefined_task_count', 'workflow', 'workflows',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'created_by', 'last_modified_by']
        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def get_predefined_task_count(self, obj):
        return obj.predefined_tasks.count()

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        first_workflow = instance.workflows.first()
        ret['workflow'] = first_workflow.id if first_workflow else None
        
        # Add associated workflows list with id and name
        ret['associated_workflows'] = [{'id': w.id, 'name': w.name} for w in instance.workflows.all()]
        return ret

    def validate_code(self, value):
        if not value:
            return value
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = self.instance.company
        if company:
            qs = StageDefinition.objects.filter(company=company, code=value)
            if self.instance:
                qs = qs.exclude(id=self.instance.id)
            if qs.exists():
                raise serializers.ValidationError("A stage with this code already exists.")
        return value

    def validate_name(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(StageDefinition, 'name', value, self.instance, company, 'A Stage with this name already exists.')
        return value.strip() if value else value

    def validate_predecessor_stage(self, value):
        if not value:
            return value
        current_id = self.instance.id if self.instance else None
        if current_id and value.id == current_id:
            raise serializers.ValidationError("A stage cannot be its own predecessor.")

        visited = set()
        current_predecessor = value
        depth = 0
        while current_predecessor and depth < 100:
            if current_id and current_predecessor.id == current_id:
                raise serializers.ValidationError("Circular dependency detected in predecessor stages.")
            if current_predecessor.id in visited:
                break
            visited.add(current_predecessor.id)
            current_predecessor = current_predecessor.predecessor_stage
            depth += 1
        return value

    def validate(self, attrs):
        invoice_trigger = attrs.get('invoice_trigger', getattr(self.instance, 'invoice_trigger', False))
        invoice_percentage = attrs.get('invoice_percentage', getattr(self.instance, 'invoice_percentage', None))
        
        if invoice_trigger:
            if invoice_percentage is None:
                raise serializers.ValidationError({"invoice_percentage": "Invoice percentage is required when invoice trigger is enabled."})
            if not (0 <= invoice_percentage <= 100):
                raise serializers.ValidationError({"invoice_percentage": "Invoice percentage must be between 0 and 100."})
        
        expected_duration_days = attrs.get('expected_duration_days', getattr(self.instance, 'expected_duration_days', 0))
        if expected_duration_days is not None and expected_duration_days < 0:
            raise serializers.ValidationError({"expected_duration_days": "Estimated duration cannot be negative."})
        
        # Only validate predecessor vs workflow if BOTH are explicitly provided in this request
        # (don't mix attrs from request with values from self.instance — this causes false PATCH failures)
        workflow = attrs.get('workflow')
        predecessor_stage = attrs.get('predecessor_stage')  # Only from incoming request, not self.instance
        
        if predecessor_stage and workflow:
            from .models import WorkflowStage
            if not WorkflowStage.objects.filter(workflow=workflow, stage=predecessor_stage).exists():
                raise serializers.ValidationError({"predecessor_stage": "Predecessor stage must belong to the same workflow."})
                
        return attrs

    def create(self, validated_data):
        workflow = validated_data.pop('workflow', None)
        workflows = validated_data.pop('workflows', None)
        predefined_tasks_data = validated_data.pop('predefined_tasks', [])
        
        stage = super().create(validated_data)
        
        if workflows is not None:
            from .models import WorkflowStage
            for wf in workflows:
                WorkflowStage.objects.create(workflow=wf, stage=stage, order=stage.order)
        elif workflow:
            from .models import WorkflowStage
            WorkflowStage.objects.create(workflow=workflow, stage=stage, order=stage.order)
            
        request = self.context.get('request')
        company = request.user.company if request and hasattr(request, 'user') else stage.company
        
        for task_data in predefined_tasks_data:
            PredefinedTask.objects.create(
                stage=stage,
                company=company,
                name=task_data.get('name'),
                estimated_hours=task_data.get('estimated_hours'),
                priority=task_data.get('priority', 'medium'),
                is_mandatory=task_data.get('is_mandatory', True)
            )
            
        return stage

    def update(self, instance, validated_data):
        # Pop workflow — it's write-only and handled via WorkflowStage, not a direct field on StageDefinition
        validated_data.pop('workflow', None)
        workflows = validated_data.pop('workflows', None)
        predefined_tasks_data = validated_data.pop('predefined_tasks', None)

        # Save color and all other direct fields
        instance = super().update(instance, validated_data)

        if workflows is not None:
            from .models import WorkflowStage
            WorkflowStage.objects.filter(stage=instance).delete()
            for wf in workflows:
                WorkflowStage.objects.create(workflow=wf, stage=instance, order=instance.order)

        if predefined_tasks_data is not None:
            request = self.context.get('request')
            company = request.user.company if request and hasattr(request, 'user') else instance.company

            existing_tasks = {task.id: task for task in instance.predefined_tasks.all()}
            incoming_task_ids = [item.get('id') for item in predefined_tasks_data if item.get('id') is not None]

            # Delete tasks that are not in the new payload
            for task_id, task in existing_tasks.items():
                if task_id not in incoming_task_ids:
                    task.delete()

            # Update or Create tasks
            for task_data in predefined_tasks_data:
                task_id = task_data.get('id')
                if task_id and task_id in existing_tasks:
                    task = existing_tasks[task_id]
                    task.name = task_data.get('name', task.name)
                    task.estimated_hours = task_data.get('estimated_hours', task.estimated_hours)
                    task.priority = task_data.get('priority', task.priority)
                    task.is_mandatory = task_data.get('is_mandatory', task.is_mandatory)
                    task.save()
                else:
                    PredefinedTask.objects.create(
                        stage=instance,
                        company=company,
                        name=task_data.get('name'),
                        estimated_hours=task_data.get('estimated_hours'),
                        priority=task_data.get('priority', 'medium'),
                        is_mandatory=task_data.get('is_mandatory', True)
                    )

        return instance

class WorkflowTemplateSerializer(serializers.ModelSerializer):
    stages = StageDefinitionSerializer(many=True, read_only=True)
    stage_ids = serializers.ListField(
        child=serializers.PrimaryKeyRelatedField(queryset=StageDefinition.objects.all()),
        required=False,
        write_only=True
    )
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    total_stages = serializers.SerializerMethodField()

    class Meta:
        model = WorkflowTemplate
        fields = [
            'id', 'name', 'code', 'description', 'industry_tag', 'estimated_total_duration_days',
            'allow_ad_hoc_tasks', 'is_default_workflow', 'version', 'product_types', 'is_active', 'stages', 'stage_ids', 'total_stages',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'created_by', 'last_modified_by', 'total_stages']

    def get_total_stages(self, obj):
        return obj.stages.count()

    def validate(self, data):
        request = self.context.get('request')
        company = request.user.company if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = self.instance.company
            
        name = data.get('name')
        code = data.get('code')
        is_default_workflow = data.get('is_default_workflow')
        product_types = data.get('product_types', [])
        
        if company:
            # Case-insensitive name uniqueness check
            if name:
                name_query = WorkflowTemplate.objects.filter(company=company, name__iexact=name.strip())
                if self.instance:
                    name_query = name_query.exclude(pk=self.instance.pk)
                if name_query.exists():
                    raise serializers.ValidationError(
                        {"name": f'A Workflow named "{name.strip().title()}" already exists. Please choose a different name.'}
                    )

            if code:
                query = WorkflowTemplate.objects.filter(company=company, code=code)
                if self.instance:
                    query = query.exclude(pk=self.instance.pk)
                if query.exists():
                    raise serializers.ValidationError({"code": "A workflow with this code already exists for your company."})
                    
            if is_default_workflow and product_types:
                for pt in product_types:
                    query = pt.workflows.filter(is_default_workflow=True)
                    if self.instance:
                        query = query.exclude(pk=self.instance.pk)
                    if query.exists():
                        raise serializers.ValidationError({"is_default_workflow": f"Product Type '{pt.name}' already has a default workflow."})
                        
        stage_ids = data.get('stage_ids')
        if stage_ids:
            inactive_stages = [stage.name for stage in stage_ids if not getattr(stage, 'is_active', True)]
            if inactive_stages:
                raise serializers.ValidationError({"stage_ids": f"Inactive stage(s) cannot be added to a workflow: {', '.join(inactive_stages)}"})

        return data

    def create(self, validated_data):
        stage_ids = validated_data.pop('stage_ids', [])
        product_types = validated_data.pop('product_types', [])
        
        if not validated_data.get('estimated_total_duration_days') and stage_ids:
            total_duration = sum(stage.expected_duration_days for stage in stage_ids)
            if total_duration > 0:
                validated_data['estimated_total_duration_days'] = total_duration
        
        workflow = super().create(validated_data)
        
        if product_types:
            workflow.product_types.set(product_types)
            
        if stage_ids:
            for idx, stage in enumerate(stage_ids):
                WorkflowStage.objects.create(workflow=workflow, stage=stage, order=idx)
                
        return workflow

    def update(self, instance, validated_data):
        stage_ids = validated_data.pop('stage_ids', None)
        product_types = validated_data.pop('product_types', None)
        
        if 'estimated_total_duration_days' in validated_data and not validated_data.get('estimated_total_duration_days'):
            stages_to_sum = stage_ids if stage_ids is not None else instance.stages.all()
            total_duration = sum(stage.expected_duration_days for stage in stages_to_sum)
            if total_duration > 0:
                validated_data['estimated_total_duration_days'] = total_duration
        
        workflow = super().update(instance, validated_data)
        
        if product_types is not None:
            workflow.product_types.set(product_types)
            
        if stage_ids is not None:
            workflow.stages.clear()
            for idx, stage in enumerate(stage_ids):
                WorkflowStage.objects.create(workflow=workflow, stage=stage, order=idx)
                
        return workflow


        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def validate_name(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import WorkflowTemplate
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(WorkflowTemplate, 'name', value, self.instance, company, 'A Workflow with this name already exists.')
        return value.strip() if value else value

class ProductTypeSerializer(serializers.ModelSerializer):
    work_model_display = serializers.CharField(source='get_work_model_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    workflows = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=WorkflowTemplate.objects.all(),
        required=False
    )

    class Meta:
        model = ProductType
        fields = [
            'id', 'name', 'display_alias', 'description', 'work_model', 'work_model_display',
            'color', 'icon', 'is_active', 'is_billable', 'default_priority', 'workflows',
            'created_by', 'created_by_name', 'created_at', 
            'last_modified_by', 'last_modified_by_name', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'created_by', 'last_modified_by']

    def validate_name(self, value):
        """
        Preserve the name exactly as entered (after trim), require at least one letter
        or number, and enforce case/space-insensitive uniqueness per company.
        """
        from zitrflow_backend.validators import (
            validate_name_has_letter_or_number,
            validate_unique_name_ignore_space_case,
        )
        from .models import ProductType

        value = validate_name_has_letter_or_number(value)

        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)

        if company:
            validate_unique_name_ignore_space_case(
                ProductType, 'name', value, self.instance, company,
                'A Product Type with this name already exists.'
            )

        return value

    def create(self, validated_data):
        workflows = validated_data.pop('workflows', [])
        product_type = super().create(validated_data)
        if workflows:
            for wf in workflows:
                wf.product_types.add(product_type)
        return product_type

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        ret['workflows'] = [{'id': wf.id, 'name': wf.name} for wf in instance.workflows.all()]
        return ret

    def update(self, instance, validated_data):
        workflows = validated_data.pop('workflows', None)
        product_type = super().update(instance, validated_data)
        if workflows is not None:
            # Clear existing links
            for wf in instance.workflows.all():
                wf.product_types.remove(instance)
            # Add new links
            for wf in workflows:
                wf.product_types.add(instance)
        return product_type


class StatusReasonSerializer(serializers.ModelSerializer):
    class Meta:
        model = StatusReason
        fields = ['id', 'reason_type', 'label', 'order', 'is_active', 'requires_free_text']
        read_only_fields = ['id']


class ProductFollowUpTypeSerializer(serializers.ModelSerializer):
    icon_url = serializers.SerializerMethodField()
    # Explicit default — multipart/HTML forms still coerce omitted booleans to False
    # (handled in ProductFollowUpTypeListAPIView.perform_create).
    is_active = serializers.BooleanField(required=False, default=True)

    class Meta:
        model = ProductFollowUpType
        fields = ['id', 'name', 'icon', 'icon_url', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at', 'icon_url']
        extra_kwargs = {
            'icon': {'write_only': True, 'required': False, 'allow_null': True},
        }

    def get_icon_url(self, obj):
        if not obj.icon:
            return None
        request = self.context.get('request')
        url = obj.icon.url
        if request is not None:
            return request.build_absolute_uri(url)
        return url

    def validate_name(self, value: str):
        name = (value or '').strip()
        if not name:
            raise serializers.ValidationError('Name is required.')
        request = self.context.get('request')
        company = getattr(getattr(request, 'user', None), 'company', None)
        qs = ProductFollowUpType.objects.filter(company=company, name__iexact=name)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if company and qs.exists():
            raise serializers.ValidationError('A follow-up type with this name already exists.')
        return name

    def validate_icon(self, value):
        if not value:
            return value
        filename = (getattr(value, 'name', '') or '').lower()
        content_type = (getattr(value, 'content_type', '') or '').lower()
        is_svg_name = filename.endswith('.svg')
        is_svg_type = content_type in ('image/svg+xml', 'image/svg', 'text/xml', 'application/xml', '')
        if not is_svg_name:
            raise serializers.ValidationError('Only SVG files are allowed.')
        if content_type and not is_svg_type and 'svg' not in content_type:
            raise serializers.ValidationError('Only SVG files are allowed.')
        # Soft content check — reject obvious non-SVG payloads
        try:
            head = value.read(256)
            value.seek(0)
            text = head.decode('utf-8', errors='ignore').lstrip().lower()
            if text and '<svg' not in text and not text.startswith('<?xml'):
                raise serializers.ValidationError('File content is not a valid SVG.')
        except serializers.ValidationError:
            raise
        except Exception:
            pass
        return value


class ChecklistTemplateItemSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)

    class Meta:
        model = ChecklistTemplateItem
        fields = ['id', 'checklist', 'content', 'item_type', 'is_mandatory', 'order', 'created_by', 'created_by_name', 'created_at', 'last_modified_by', 'last_modified_by_name', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at', 'created_by', 'last_modified_by']


class ChecklistRepositorySerializer(serializers.ModelSerializer):
    template_items = ChecklistTemplateItemSerializer(many=True, read_only=True)
    item_count = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    bulk_items = serializers.ListField(
        child=serializers.CharField(),
        write_only=True,
        required=False
    )

    class Meta:
        model = ChecklistRepository
        fields = ['id', 'name', 'code', 'description', 'category', 'linked_workflow_stage', 'bulk_input_method', 'paste_text_area', 'upload_file', 'version', 'is_active', 'template_items', 'bulk_items', 'item_count', 'created_by', 'created_by_name', 'created_at', 'last_modified_by', 'last_modified_by_name', 'updated_at']
        read_only_fields = ['id', 'version', 'created_at', 'updated_at', 'created_by', 'last_modified_by']

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        # Lightweight list payloads for dropdowns (skip nested template items)
        if request is not None and str(request.query_params.get('summary', '')).lower() in ('1', 'true', 'yes'):
            fields.pop('template_items', None)
            fields.pop('paste_text_area', None)
            fields.pop('upload_file', None)
        return fields

    def to_internal_value(self, data):
        import json
        # multipart/form-data sends JSON fields as strings — parse category back to a list
        mutable_data = data.copy() if hasattr(data, 'copy') else dict(data)

        if 'category' in mutable_data and isinstance(mutable_data.get('category'), str):
            try:
                parsed_cat = json.loads(mutable_data['category'])
                # Use setlist for QueryDict so DRF's JSONField gets a real list
                if hasattr(mutable_data, 'setlist'):
                    mutable_data.setlist('category', parsed_cat)
                else:
                    mutable_data['category'] = parsed_cat
            except json.JSONDecodeError:
                pass

        if 'bulk_items_json' in mutable_data and isinstance(mutable_data.get('bulk_items_json'), str):
            try:
                parsed_items = json.loads(mutable_data['bulk_items_json'])
                if isinstance(parsed_items, list):
                    if hasattr(mutable_data, 'setlist'):
                        mutable_data.setlist('bulk_items', parsed_items)
                    else:
                        mutable_data['bulk_items'] = parsed_items
            except (json.JSONDecodeError, TypeError):
                pass

        if 'is_active' not in mutable_data and not self.instance:
            if hasattr(mutable_data, 'setlist'):
                mutable_data.setlist('is_active', ['true'])
            else:
                mutable_data['is_active'] = True

        return super().to_internal_value(mutable_data)

    def get_item_count(self, obj):
        return obj.template_items.count()

    def create(self, validated_data):
        bulk_items = validated_data.pop('bulk_items', [])

        checklist = super().create(validated_data)

        if bulk_items:
            items_to_create = []
            for idx, content in enumerate(bulk_items):
                if content.strip():
                    items_to_create.append(
                        ChecklistTemplateItem(
                            company=checklist.company,
                            checklist=checklist,
                            content=content.strip(),
                            order=idx,
                            created_by=checklist.created_by
                        )
                    )
            if items_to_create:
                ChecklistTemplateItem.objects.bulk_create(items_to_create)
        return checklist

    def validate_name(self, value: str):
        from zitrflow_backend.validators import validate_unique_name_ignore_space_case
        from .models import ChecklistRepository
        request = self.context.get('request')
        company = getattr(request.user, 'company', None) if request and hasattr(request, 'user') else None
        if not company and self.instance:
            company = getattr(self.instance, 'company', None)
        if company:
            validate_unique_name_ignore_space_case(ChecklistRepository, 'name', value, self.instance, company, 'A Checklist with this name already exists.')
        return value.strip() if value else value


# ─── Lean list / options serializers ─────────────────────────────────────────

class ProductTypeOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductType
        fields = ('id', 'name', 'display_alias', 'is_active')
        read_only_fields = fields


class ProductTypeListSerializer(serializers.ModelSerializer):
    """Table/card product-type rows; workflows as id+name only (expects prefetch)."""
    work_model_display = serializers.CharField(source='get_work_model_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    workflows = serializers.SerializerMethodField()

    class Meta:
        model = ProductType
        fields = (
            'id', 'name', 'display_alias', 'description', 'work_model', 'work_model_display',
            'color', 'icon', 'is_active', 'is_billable', 'default_priority', 'workflows',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at',
        )
        read_only_fields = fields

    def get_workflows(self, obj):
        return [{'id': wf.id, 'name': wf.name} for wf in obj.workflows.all()]


class WorkflowTemplateOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkflowTemplate
        fields = ('id', 'name', 'code', 'is_active')
        read_only_fields = fields


class WorkflowTemplateListSerializer(serializers.ModelSerializer):
    """Lean workflow list: no nested stages/predefined_tasks. Prefer annotated stage_count."""
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    total_stages = serializers.SerializerMethodField()
    stage_count = serializers.SerializerMethodField()

    class Meta:
        model = WorkflowTemplate
        fields = (
            'id', 'name', 'code', 'description', 'industry_tag', 'estimated_total_duration_days',
            'allow_ad_hoc_tasks', 'is_default_workflow', 'version', 'is_active',
            'total_stages', 'stage_count',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at',
        )
        read_only_fields = fields

    def get_total_stages(self, obj):
        if hasattr(obj, 'annotated_stage_count'):
            return int(obj.annotated_stage_count or 0)
        return obj.stages.count()

    def get_stage_count(self, obj):
        return self.get_total_stages(obj)


class StageDefinitionOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = StageDefinition
        fields = ('id', 'name', 'code', 'order', 'is_active')
        read_only_fields = fields


class StageDefinitionListSerializer(serializers.ModelSerializer):
    """Lean stage list: no nested predefined_tasks. Prefer annotated predefined_task_count."""
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)
    predefined_task_count = serializers.SerializerMethodField()
    associated_workflows = serializers.SerializerMethodField()
    workflow = serializers.SerializerMethodField()

    class Meta:
        model = StageDefinition
        fields = (
            'id', 'name', 'code', 'order', 'description', 'predecessor_stage',
            'expected_duration_days', 'invoice_trigger', 'invoice_percentage', 'deliverable',
            'client_approval_required', 'linked_checklist', 'color', 'is_active',
            'predefined_task_count', 'workflow', 'associated_workflows',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at',
        )
        read_only_fields = fields

    def get_predefined_task_count(self, obj):
        if hasattr(obj, 'annotated_predefined_task_count'):
            return int(obj.annotated_predefined_task_count or 0)
        return obj.predefined_tasks.count()

    def get_associated_workflows(self, obj):
        return [{'id': w.id, 'name': w.name} for w in obj.workflows.all()]

    def get_workflow(self, obj):
        workflows = list(obj.workflows.all())
        return workflows[0].id if workflows else None


class ChecklistRepositoryOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChecklistRepository
        fields = ('id', 'name', 'category', 'is_active')
        read_only_fields = fields


class ChecklistRepositoryListSerializer(serializers.ModelSerializer):
    """Lean checklist list: no nested template_items. Prefer annotated item_count."""
    item_count = serializers.SerializerMethodField()
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    last_modified_by_name = serializers.CharField(source='last_modified_by.full_name', read_only=True)

    class Meta:
        model = ChecklistRepository
        fields = (
            'id', 'name', 'code', 'description', 'category', 'linked_workflow_stage',
            'bulk_input_method', 'version', 'is_active', 'item_count',
            'created_by', 'created_by_name', 'created_at',
            'last_modified_by', 'last_modified_by_name', 'updated_at',
        )
        read_only_fields = fields

    def get_item_count(self, obj):
        if hasattr(obj, 'annotated_item_count'):
            return int(obj.annotated_item_count or 0)
        return obj.template_items.count()
