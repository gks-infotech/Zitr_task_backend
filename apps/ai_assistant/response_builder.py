"""
response_builder.py — Formats raw data into structured AI responses.
Each builder returns { answer: str, data: list|dict, suggested_followups: list }
"""
from django.utils import timezone


def _fmt_date(d):
    if not d:
        return "N/A"
    return str(d)


def build_delayed_projects(data: list) -> dict:
    count = len(data)
    if count == 0:
        return {
            "answer": "Great news! No projects are currently delayed. All projects are on track.",
            "data": [],
            "suggested_followups": ["Show all project progress", "Which employee is overloaded?"],
        }
    names = ", ".join([p["name"] for p in data[:3]])
    answer = f"{count} project{'s are' if count > 1 else ' is'} currently delayed: {names}{'...' if count > 3 else ''}."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": [
            f"Show overdue tasks for {data[0]['name']}",
            "Who should I reassign resources to?",
            "Show pending reviews",
        ],
    }


def build_overloaded_team(data: list) -> dict:
    overloaded = [m for m in data if m.get("overloaded")]
    if not overloaded:
        return {
            "answer": "No team member appears overloaded right now. Workload seems balanced.",
            "data": data,
            "suggested_followups": ["Show team workload details", "Show delayed projects"],
        }
    names = ", ".join([m["user"] for m in overloaded[:3]])
    answer = f"{len(overloaded)} team member{'s are' if len(overloaded) > 1 else ' is'} currently overloaded: {names}."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Show overdue tasks", "Which project is delayed?"],
    }


def build_project_status(data: dict | None, entity: str) -> dict:
    if not data:
        name = entity or "that project"
        return {
            "answer": f"I couldn'\''t find a project matching '{name}'. Please check the name and try again.",
            "data": None,
            "suggested_followups": ["Show all project progress", "Which project is delayed?"],
        }
    stages_done = sum(1 for s in data["stages"] if s["status"] == "completed")
    total_stages = len(data["stages"])
    stage_info = f" ({stages_done}/{total_stages} stages done)" if total_stages else ""
    answer = (
        f"**{data['name']}** ({data['code']}) is {data['status'].replace('_', ' ')} "
        f"at {data['completion_percentage']:.0f}% completion{stage_info}. "
        f"Owner: {data['owner'] or 'N/A'}. Due: {_fmt_date(data['planned_end_date'])}. "
        f"Open tasks: {data['open_tasks']}, Overdue tasks: {data['overdue_tasks']}."
    )
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": [
            f"Show overdue tasks for {data['name']}",
            "Show pending reviews",
            "Which employee is overloaded?",
        ],
    }


def build_overdue_tasks(data: list) -> dict:
    count = len(data)
    if count == 0:
        return {
            "answer": "No overdue tasks found. Everything is on schedule!",
            "data": [],
            "suggested_followups": ["Show upcoming follow-ups", "Show project progress"],
        }
    answer = f"There are {count} overdue task{'s' if count > 1 else ''}. The oldest ones are shown below."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Show delayed projects", "Who is overloaded?"],
    }


def build_upcoming_followups(data: list) -> dict:
    count = len(data)
    if count == 0:
        return {
            "answer": "No follow-ups are due in the next 7 days. You'\''re all caught up!",
            "data": [],
            "suggested_followups": ["Show overdue tasks", "Show pending reviews"],
        }
    answer = f"You have {count} follow-up{'s' if count > 1 else ''} due in the next 7 days."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Show overdue tasks", "Show pending reviews"],
    }


def build_pending_reviews(data: list) -> dict:
    count = len(data)
    if count == 0:
        return {
            "answer": "No tasks are currently pending review. Review queue is clear!",
            "data": [],
            "suggested_followups": ["Show overdue tasks", "Show team workload"],
        }
    answer = f"{count} task{'s are' if count > 1 else ' is'} currently pending review."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Show delayed projects", "Show overdue tasks"],
    }


def build_team_workload(data: list) -> dict:
    if not data:
        return {
            "answer": "No active task assignments found.",
            "data": [],
            "suggested_followups": [],
        }
    top = data[0]
    answer = f"Here'\''s the current team workload. {top['user']} has the most open tasks ({top['open_tasks']})."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Who is overloaded?", "Show delayed projects"],
    }


def build_activity_summary(data: list, days: int = 7) -> dict:
    count = len(data)
    if count == 0:
        return {
            "answer": f"No activity recorded in the last {days} days.",
            "data": [],
            "suggested_followups": [],
        }
    answer = f"Here'\''s a summary of the last {days} days — {count} recent activities recorded."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Show overdue tasks", "Which project is delayed?"],
    }


def build_project_progress(data: list) -> dict:
    count = len(data)
    if count == 0:
        return {
            "answer": "No active projects found.",
            "data": [],
            "suggested_followups": [],
        }
    completed = sum(1 for p in data if float(p["completion_percentage"]) >= 100)
    answer = f"Showing completion progress for {count} project{'s' if count > 1 else ''}. {completed} are fully completed."
    return {
        "answer": answer,
        "data": data,
        "suggested_followups": ["Which project is delayed?", "Show overdue tasks"],
    }


def build_greeting() -> dict:
    return {
        "answer": (
            "Hi! I'\''m your Zitr Task AI Assistant 👋. I can help you with:\n\n"
            "• **Delayed projects** — Which projects are behind schedule?\n"
            "• **Team workload** — Who is overloaded?\n"
            "• **Project status** — How is [project name] doing?\n"
            "• **Overdue tasks** — What tasks are past their deadline?\n"
            "• **Follow-ups** — What follow-ups are due this week?\n"
            "• **Reviews** — What is pending review?\n\n"
            "Just ask me anything!"
        ),
        "data": None,
        "suggested_followups": [
            "Which project is delayed?",
            "Who is overloaded?",
            "Show overdue tasks",
            "Show upcoming follow-ups",
        ],
    }


def build_unknown(message: str) -> dict:
    return {
        "answer": (
            f"I'\''m not sure how to answer \"{message}\" yet. "
            "Try asking about delayed projects, overdue tasks, team workload, "
            "follow-ups, or the status of a specific project."
        ),
        "data": None,
        "suggested_followups": [
            "Which project is delayed?",
            "Show overdue tasks",
            "Who is overloaded?",
        ],
    }
