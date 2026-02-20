from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from itertools import cycle

from .forms import (
    EmployeeCreateForm,
    ExcelUploadForm,
    LoginForm,
    TaskUpdateForm,
    TeamCreateForm,
    iter_uploaded_rows,
)
from .models import Profile, TaskLead


class UserLoginView(LoginView):
    template_name = "login.html"
    authentication_form = LoginForm


def logout_user(request):
    logout(request)
    return redirect("login")


def _role(user):
    if not user.is_authenticated:
        return None
    return getattr(getattr(user, "profile", None), "role", None)


def role_required(*roles):
    def decorator(view_func):
        @login_required
        def wrapped(request, *args, **kwargs):
            if _role(request.user) not in roles:
                return HttpResponseForbidden("You do not have permission for this page.")
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


@login_required
def home(request):
    role = _role(request.user)
    if role == Profile.ROLE_ADMIN:
        return redirect("admin_dashboard")
    if role == Profile.ROLE_EMPLOYEE:
        return redirect("employee_dashboard")
    if role == Profile.ROLE_MANAGER:
        return redirect("manager_dashboard")
    return HttpResponseForbidden("Role is not set for this account.")


@role_required(Profile.ROLE_ADMIN)
def admin_dashboard(request):
    upload_form = ExcelUploadForm()
    team_form = TeamCreateForm()
    employee_form = EmployeeCreateForm()

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "create_employee":
            employee_form = EmployeeCreateForm(request.POST)
            if employee_form.is_valid():
                username = employee_form.cleaned_data["username"]
                password = employee_form.cleaned_data["password"]
                team = employee_form.cleaned_data["team"].strip()
                employee = User.objects.create_user(
                    username=username,
                    password=password,
                )
                employee.profile.role = Profile.ROLE_EMPLOYEE
                employee.profile.team = team
                employee.profile.save()
                messages.success(
                    request,
                    f"Employee '{username}' created successfully.",
                )
                return redirect("admin_dashboard")
        elif action == "create_team":
            team_form = TeamCreateForm(request.POST)
            if team_form.is_valid():
                team_name = team_form.cleaned_data["team_name"].strip()
                employees = team_form.cleaned_data["employees"]
                employee_ids = list(employees.values_list("id", flat=True))
                Profile.objects.filter(user_id__in=employee_ids).update(team=team_name)
                messages.success(
                    request,
                    f"Team '{team_name}' created/updated with {employees.count()} employees.",
                )
                return redirect("admin_dashboard")
        else:
            upload_form = ExcelUploadForm(request.POST, request.FILES)
            if not upload_form.is_valid():
                messages.error(
                    request,
                    "Please create a team first, then upload and assign tasks.",
                )
            else:
                team = upload_form.cleaned_data["team"]
                upload = upload_form.cleaned_data["file"]
                employees = list(
                    User.objects.filter(
                        profile__role=Profile.ROLE_EMPLOYEE,
                        profile__team=team,
                    ).order_by("username")
                )
                if not employees:
                    messages.error(request, f"No employees found in team '{team}'.")
                    return redirect("admin_dashboard")

                employee_cycle = cycle(employees)
                created = 0
                try:
                    for row in iter_uploaded_rows(upload):
                        name = (
                            row.get("name")
                            or row.get("customer_name")
                            or row.get("full_name")
                            or ""
                        )
                        mobile = row.get("mobile") or row.get("mobile_no") or row.get("phone") or ""
                        name = str(name).strip()
                        mobile = str(mobile).strip()
                        if name and mobile:
                            employee = next(employee_cycle)
                            TaskLead.objects.create(
                                name=name,
                                mobile_no=mobile,
                                assigned_by=request.user,
                                assigned_to=employee,
                            )
                            created += 1
                    messages.success(
                        request,
                        f"Upload successful. {created} tasks assigned across team '{team}'.",
                    )
                except Exception as exc:
                    messages.error(request, f"Upload failed: {exc}")
                return redirect("admin_dashboard")

    tasks = TaskLead.objects.select_related("assigned_to").order_by("-created_at")[:200]
    return render(
        request,
        "admin_dashboard.html",
        {
            "form": upload_form,
            "team_form": team_form,
            "employee_form": employee_form,
            "tasks": tasks,
        },
    )


@role_required(Profile.ROLE_EMPLOYEE)
def employee_dashboard(request):
    tasks = TaskLead.objects.filter(assigned_to=request.user).order_by("-updated_at", "-created_at")
    return render(request, "employee_dashboard.html", {"tasks": tasks, "status_choices": TaskLead.STATUS_CHOICES})


@role_required(Profile.ROLE_EMPLOYEE)
def update_task_status(request, task_id):
    task = get_object_or_404(TaskLead, id=task_id, assigned_to=request.user)
    if request.method != "POST":
        return redirect("employee_dashboard")

    form = TaskUpdateForm(request.POST, instance=task)
    if form.is_valid():
        updated = form.save(commit=False)
        updated.called_at = timezone.now()
        updated.save()
        messages.success(request, f"Updated status for {updated.name}.")
    else:
        messages.error(request, "Could not update this task.")
    return redirect("employee_dashboard")


@role_required(Profile.ROLE_MANAGER)
def manager_dashboard(request):
    tasks = TaskLead.objects.select_related("assigned_to", "assigned_by").order_by("-updated_at", "-created_at")
    summary = {
        "pending": tasks.filter(status=TaskLead.STATUS_PENDING).count(),
        "interested": tasks.filter(status=TaskLead.STATUS_INTERESTED).count(),
        "not_interested": tasks.filter(status=TaskLead.STATUS_NOT_INTERESTED).count(),
    }
    return render(request, "manager_dashboard.html", {"tasks": tasks, "summary": summary})
