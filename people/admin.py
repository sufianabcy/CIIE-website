from django import forms
from django.contrib import admin
from django.contrib.auth.models import Group
from django.db import IntegrityError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join

from access.models import EventJob

from .finder import clean_id, taken_by
from .models import Person, is_kl_email, normalise_email

# What each type of person has. Department is stored in `branch`.
STUDENT_FIELDS = ["kind", "email", "full_name", "phone", "institution", "branch", "year_of_study", "kl_email", "student_id"]
FACULTY_FIELDS = ["kind", "email", "full_name", "designation", "phone", "branch", "employee_id", "kl_email"]


class PersonForm(forms.ModelForm):
    """Type first (student or faculty), then their details, then whether they are an admin."""

    is_admin = forms.BooleanField(label="Admin", required=False, help_text="Can see and change everything. Only superusers grant this.")

    class Meta:
        model = Person
        fields = "__all__"
        labels = {"full_name": "Name"}

    def __init__(self, *args, kind=None, can_grant_admin=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = kind or self.instance.kind
        self.fields["is_admin"].initial = bool(self.instance.pk) and self.instance.groups.filter(name="Admin").exists()
        if not can_grant_admin:
            self.fields["is_admin"].disabled = True
        if "kind" in self.fields:
            self.fields["kind"].widget = forms.RadioSelect(choices=Person.Kind.choices)
            if self.instance.pk:
                self.fields["kind"].help_text = "Changing the type changes which details are kept here. Details of the old type stay hidden, not deleted."
        if "branch" in self.fields and self.kind == Person.Kind.FACULTY:
            self.fields["branch"].label = "Department"
        if "employee_id" in self.fields:
            self.fields["employee_id"].help_text = "Unique. Used to match faculty in Excel uploads."

    def _taken(self, what, other):
        url = reverse("admin:people_person_change", args=[other.pk])
        return forms.ValidationError(format_html(
            'Someone already uses this {}: {} ({}). <a href="{}">Open their page</a> to change their details.',
            what, other.display_name, other.get_kind_display(), url,
        ))

    def _unique(self, name, what, value):
        """The value, unless someone else already has it. One that isn't being changed is left alone."""
        other = taken_by(name, value, besides=self.instance) if name in self.changed_data else None
        if other:
            raise self._taken(what, other)
        return value

    def clean_email(self):
        return self._unique("email", "email", normalise_email(self.cleaned_data.get("email")))

    def clean_kl_email(self):
        return self._unique("kl_email", "email", normalise_email(self.cleaned_data.get("kl_email")))

    def clean_student_id(self):
        return self._unique("student_id", "KL ID", clean_id(self.cleaned_data.get("student_id")))

    def clean_employee_id(self):
        return self._unique("employee_id", "employee ID", " ".join((self.cleaned_data.get("employee_id") or "").split()))

    def clean(self):
        cleaned = super().clean()
        if self.kind == Person.Kind.FACULTY and "employee_id" in self.fields and not cleaned.get("employee_id"):
            self.add_error("employee_id", "Faculty need an employee ID.")
        return cleaned


class WorkFilter(admin.SimpleListFilter):
    """The admins, or everyone with one kind of job at some event."""

    title = "what they do"
    parameter_name = "does"

    def lookups(self, request, model_admin):
        return [("admin", "Admin"), *EventJob.Job.choices]

    def queryset(self, request, queryset):
        if self.value() == "admin":
            return queryset.filter(pk__in=Person.objects.admins())
        if self.value():
            return queryset.filter(pk__in=EventJob.objects.active().filter(job=self.value()).values("person"))
        return queryset


@admin.register(Person)
class PersonAdmin(admin.ModelAdmin):
    form = PersonForm
    list_display = ["display_name", "kind", "email", "id_number", "work_badges", "is_active", "date_joined"]
    list_filter = ["kind", "is_active", WorkFilter, "source"]
    search_fields = ["full_name", "email", "kl_email", "student_id", "phone", "employee_id", "login_id"]
    ordering = ["-date_joined"]
    readonly_fields = ["jobs_at_events", "date_joined", "last_login", "profile_completed_at", "source", "login_id", "failed_password_signins"]
    actions = ["deactivate", "reactivate", "unlock_password"]

    # --- Which fields, for which type ---------------------------------------------------------

    def _kind(self, request, obj=None):
        chosen = request.POST.get("kind") or request.GET.get("type")
        if chosen in Person.Kind.values:
            return chosen
        return obj.kind if obj else None

    def get_fieldsets(self, request, obj=None):
        kind = self._kind(request, obj) or Person.Kind.STUDENT
        details = FACULTY_FIELDS if kind == Person.Kind.FACULTY else STUDENT_FIELDS
        fieldsets = [
            ("Faculty member" if kind == Person.Kind.FACULTY else "Student", {"fields": details}),
            ("What they do", {"fields": [*(["jobs_at_events"] if obj else []), "is_admin", "is_active"],
                              "description": "Who organises, volunteers or judges is chosen on each event's own pages. Keep two admins at all times."}),
        ]
        if obj:
            fieldsets += [
                ("Password sign-in", {"classes": ["collapse"],
                                   "fields": ["login_id", "must_change_password", "temp_password_expires_at", "failed_password_signins"],
                                   "description": "Temporary passwords are emailed from an event's Faculty, Students or People page, or made once in a hackathon's passwords Excel."}),
                ("Dates", {"classes": ["collapse"], "fields": ["date_joined", "last_login", "profile_completed_at", "source"]}),
            ]
        if request.user.is_superuser:
            fieldsets.append(("Advanced (superusers)", {"classes": ["collapse"], "fields": ["kl_verified_at", "is_superuser"],
                                                        "description": "The first is set by itself when a KL email is saved."}))
        return fieldsets

    def get_form(self, request, obj=None, change=False, **kwargs):
        form_class = super().get_form(request, obj, change=change, **kwargs)
        kind = self._kind(request, obj) or Person.Kind.STUDENT
        can_grant_admin = request.user.is_superuser

        class Form(form_class):
            def __init__(self, *args, **kw):
                kw.setdefault("kind", kind)
                kw.setdefault("can_grant_admin", can_grant_admin)
                super().__init__(*args, **kw)

        return Form

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        if request.GET.get("type") in Person.Kind.values:
            initial["kind"] = request.GET["type"]
        return initial

    def add_view(self, request, form_url="", extra_context=None):
        """Ask "Student or faculty?" first; the form that follows has only that type's details."""
        if request.method == "GET" and request.GET.get("type") not in Person.Kind.values:
            return render(request, "admin/people/person/choose_type.html", {
                **self.admin_site.each_context(request), "title": "Add a person", "opts": self.model._meta,
            })
        return self._safely(request, lambda: super(PersonAdmin, self).add_view(request, form_url, extra_context))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        return self._safely(request, lambda: super(PersonAdmin, self).change_view(request, object_id, form_url, extra_context))

    def _safely(self, request, view):
        """Safety net: if two saves race (say, a double-clicked Save) the database refuses the second; say so, never a 500."""
        try:
            return view()
        except IntegrityError:
            self.message_user(
                request, "Not saved: someone else already uses that email, KL ID or employee ID (it may have just been saved twice). "
                "Search the people list for them.", level="error",
            )
            return redirect(request.get_full_path())

    # --- Saving -----------------------------------------------------------------------------------

    def save_model(self, request, obj, form, change):
        if obj.kl_email and is_kl_email(obj.kl_email) and not obj.kl_verified_at:
            obj.kl_verified_at = timezone.now()  # an admin entering it counts as verified
        if not obj.pk:
            obj.set_unusable_password()  # they choose one after an emailed code, or get login details
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        person, admins = form.instance, Group.objects.get_or_create(name="Admin")[0]
        if not form.fields["is_admin"].disabled:
            (person.groups.add if form.cleaned_data["is_admin"] else person.groups.remove)(admins)
        if person.is_staff != person.is_portal_admin:
            person.is_staff = person.is_portal_admin
            person.save(update_fields=["is_staff"])

    # --- List -------------------------------------------------------------------------------------

    @admin.display(description="KL ID / employee ID")
    def id_number(self, obj):
        return obj.employee_id if obj.kind == Person.Kind.FACULTY else obj.student_id

    @admin.display(description="Does")
    def work_badges(self, obj):
        jobs = {row.job for row in obj.jobs.all() if row.is_active}
        badges = ["Admin"] if obj.is_superuser or any(g.name == "Admin" for g in obj.groups.all()) else []
        badges += [label for job, label in EventJob.Job.choices if job in jobs]
        return format_html_join(" ", '<span class="admin-tag-small">{}</span>', ((b,) for b in badges)) or "—"

    @admin.display(description="Jobs at events")
    def jobs_at_events(self, obj):
        rows = obj.jobs.select_related("event").order_by("-event__starts_at")
        return format_html_join(format_html("<br>"), '{}{}: <a href="{}">{}</a>', (
            (row.get_job_display(), "" if row.is_active else " (off)", reverse("event_people", args=[row.event.slug]), row.event.title)
            for row in rows)) or "None"

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("groups", "jobs")

    def has_delete_permission(self, request, obj=None):
        return False  # people are deactivated, never deleted

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            fields.append("is_superuser")
        return fields

    @admin.action(description="Deactivate (they can no longer sign in)")
    def deactivate(self, request, queryset):
        n = queryset.exclude(pk=request.user.pk).update(is_active=False)
        self.message_user(request, f"{n} person(s) deactivated.")

    @admin.action(description="Unlock password sign-in after too many wrong tries")
    def unlock_password(self, request, queryset):
        n = queryset.update(failed_password_signins=0)
        self.message_user(request, f"{n} person(s) unlocked.")

    @admin.action(description="Reactivate")
    def reactivate(self, request, queryset):
        n = queryset.update(is_active=True)
        self.message_user(request, f"{n} person(s) reactivated.")


admin.site.unregister(Group)
