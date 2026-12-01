from django.contrib import admin
from .models import Company, Branch, Department, Team, Designation

@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'owner', 'is_active', 'timezone')
    list_filter = ('is_active',)
    search_fields = ('name', 'slug')
    prepopulated_fields = {'slug': ('name',)}

@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'location', 'is_active')
    list_filter = ('company', 'is_active')
    search_fields = ('name', 'location')

@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'branch', 'head', 'is_active')
    list_filter = ('company', 'is_active')
    search_fields = ('name',)

@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'department', 'lead', 'is_active')
    list_filter = ('company', 'is_active')
    search_fields = ('name',)

@admin.register(Designation)
class DesignationAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'department', 'level', 'is_active')
    list_filter = ('company', 'is_active')
    search_fields = ('name',)
