"""
views.py — AI Assistant Chat API View.
POST /api/v1/ai-assistant/chat/
"""
import logging

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from apps.tenancy.mixins import BranchScopedMixin

from .intent_engine import classify_intent
from .data_fetcher import (
    get_delayed_projects,
    get_overloaded_team,
    get_project_status,
    get_overdue_tasks,
    get_upcoming_followups,
    get_pending_reviews,
    get_team_workload,
    get_activity_summary,
    get_project_progress,
)
from .response_builder import (
    build_delayed_projects,
    build_overloaded_team,
    build_project_status,
    build_overdue_tasks,
    build_upcoming_followups,
    build_pending_reviews,
    build_team_workload,
    build_activity_summary,
    build_project_progress,
    build_greeting,
    build_unknown,
)

logger = logging.getLogger(__name__)


class AIChatView(BranchScopedMixin, APIView):
    """
    POST /api/v1/ai-assistant/chat/
    Body: { "message": "Which project is delayed?" }
    Response: { "intent": str, "answer": str, "data": any, "suggested_followups": list }
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        message = (request.data.get("message") or "").strip()
        if not message:
            return Response({"error": "message is required"}, status=400)

        user = request.user
        company = getattr(user, "company", None)
        if not company:
            return Response({"error": "No company associated with this user."}, status=400)

        # Resolve active branch (may be None for company-wide scope)
        branch = getattr(user, "active_branch", None)

        # ── 1. Classify intent ─────────────────────────────────────────────
        intent = classify_intent(message)
        intent_name = intent["name"]
        entity = intent.get("entity")

        logger.info(
            "AI Chat | user=%s | intent=%s | entity=%s | message=%s",
            user.id, intent_name, entity, message[:120],
        )

        # ── 2. Fetch data + Build response ─────────────────────────────────
        try:
            if intent_name == "delayed_projects":
                data = get_delayed_projects(company, branch, user=user)
                result = build_delayed_projects(data)

            elif intent_name == "overloaded_team":
                data = get_overloaded_team(company, branch, user=user)
                result = build_overloaded_team(data)

            elif intent_name == "project_status":
                data = get_project_status(company, entity, branch, user=user)
                result = build_project_status(data, entity)

            elif intent_name == "overdue_tasks":
                data = get_overdue_tasks(company, branch, user=user)
                result = build_overdue_tasks(data)

            elif intent_name == "upcoming_followups":
                data = get_upcoming_followups(company, branch, user=user)
                result = build_upcoming_followups(data)

            elif intent_name == "pending_reviews":
                data = get_pending_reviews(company, branch, user=user)
                result = build_pending_reviews(data)

            elif intent_name == "team_workload":
                data = get_team_workload(company, branch, user=user)
                result = build_team_workload(data)

            elif intent_name == "activity_summary":
                data = get_activity_summary(company, branch, user=user)
                result = build_activity_summary(data)

            elif intent_name == "project_progress":
                data = get_project_progress(company, branch, user=user)
                result = build_project_progress(data)

            elif intent_name == "greeting":
                result = build_greeting()

            else:
                result = build_unknown(message)

        except Exception as exc:
            logger.exception("AI Chat error for intent %s: %s", intent_name, exc)
            return Response(
                {"error": "An error occurred while processing your request. Please try again."},
                status=500,
            )

        return Response({
            "intent": intent_name,
            "entity": entity,
            "answer": result["answer"],
            "data": result["data"],
            "suggested_followups": result.get("suggested_followups", []),
        })
