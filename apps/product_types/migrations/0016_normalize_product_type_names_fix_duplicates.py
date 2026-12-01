"""
Data migration: 
1. Fix all existing ProductType names to Title Case (standard format).
2. Remove any case-insensitive duplicate entries that arise from the normalization,
   keeping the one that already has the correct Title Case (or the most recently
   updated one if both differ).
"""
from django.db import migrations
from django.db.models import Count


def normalize_names_and_remove_duplicates(apps, schema_editor):
    ProductType = apps.get_model('product_types', 'ProductType')

    # Step 1: Normalize all names to Title Case
    for pt in ProductType.objects.all():
        normalized = pt.name.strip().title()
        if pt.name != normalized:
            pt.name = normalized
            pt.save()

    # Step 2: For each company, find case-insensitive duplicates and keep the
    # one with the most complete data (has display_alias or workflow), or if
    # equal, keep the oldest (first created). Delete the rest.
    from collections import defaultdict

    # Group all product types per company by their lowercased name
    seen = defaultdict(dict)  # {company_id: {lower_name: [pt, ...]}}

    for pt in ProductType.objects.select_related('company').order_by('created_at'):
        key = pt.name.lower()
        company_id = pt.company_id
        if company_id not in seen:
            seen[company_id] = {}
        if key not in seen[company_id]:
            seen[company_id][key] = []
        seen[company_id][key].append(pt)

    for company_id, name_map in seen.items():
        for lower_name, pts in name_map.items():
            if len(pts) <= 1:
                continue  # No duplicate

            # Score each entry: prefer ones that have a display_alias set
            def score(pt):
                s = 0
                if pt.display_alias:
                    s += 10
                return s

            pts_sorted = sorted(pts, key=lambda p: (-score(p), p.created_at))
            keeper = pts_sorted[0]
            duplicates = pts_sorted[1:]

            for dup in duplicates:
                print(
                    f"Removing duplicate ProductType: '{dup.name}' "
                    f"(id={dup.id}, company_id={company_id}). "
                    f"Keeping: '{keeper.name}' (id={keeper.id})"
                )
                dup.delete()


def reverse_migration(apps, schema_editor):
    # This migration is not reversible (deleted records cannot be restored)
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('product_types', '0015_producttype_default_priority_producttype_is_billable'),
    ]

    operations = [
        migrations.RunPython(
            normalize_names_and_remove_duplicates,
            reverse_migration
        ),
    ]
