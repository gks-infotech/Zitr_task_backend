"""
intent_engine.py — Keyword-based intent classifier for Zitr Task AI Assistant.
Phase 1: Pure rule-based, zero external API cost, near-zero latency.
"""
import re

# ── Intent definitions ────────────────────────────────────────────────────────
INTENTS = [
    {
        "name": "delayed_projects",
        "keywords": ["delayed", "behind schedule", "overdue project", "late project", "not on time", "past deadline"],
        "description": "Find projects that are past their planned end date",
    },
    {
        "name": "overloaded_team",
        "keywords": ["overloaded", "too many tasks", "busy", "workload", "who has most tasks", "team load", "overwhelmed"],
        "description": "Find team members with the highest task count",
    },
    {
        "name": "project_status",
        "keywords": ["status of", "how is", "progress of", "update on", "what is happening with", "where is"],
        "description": "Get status and progress of a specific project",
    },
    {
        "name": "overdue_tasks",
        "keywords": ["overdue task", "missed task", "past due", "task overdue", "late task", "tasks overdue"],
        "description": "List all overdue tasks",
    },
    {
        "name": "upcoming_followups",
        "keywords": ["follow up", "follow-up", "followup", "due this week", "upcoming reminders", "pending follow"],
        "description": "Show upcoming follow-ups due soon",
    },
    {
        "name": "pending_reviews",
        "keywords": ["pending review", "under review", "waiting for review", "review queue", "needs review"],
        "description": "Show tasks pending review",
    },
    {
        "name": "team_workload",
        "keywords": ["team workload", "who is working on", "task distribution", "employee tasks", "member tasks"],
        "description": "Show task distribution across team members",
    },
    {
        "name": "activity_summary",
        "keywords": ["what happened", "recent activity", "activity log", "last week", "this week activity", "summary"],
        "description": "Summarize recent project activity",
    },
    {
        "name": "project_progress",
        "keywords": ["completion", "percentage", "how far", "how much done", "progress", "percent complete"],
        "description": "Show completion percentages of all projects",
    },
    {
        "name": "greeting",
        "keywords": ["hello", "hi", "hey", "good morning", "good afternoon", "help", "what can you do"],
        "description": "Handle greetings and capability queries",
    },
]


def classify_intent(message: str) -> dict:
    """
    Classify a user message into an intent.
    Returns the matched intent dict, or a fallback 'unknown' intent.
    """
    msg_lower = message.lower().strip()

    for intent in INTENTS:
        for keyword in intent["keywords"]:
            if keyword in msg_lower:
                # Extract entity (e.g., project name after "status of")
                entity = _extract_entity(msg_lower, keyword)
                return {
                    "name": intent["name"],
                    "description": intent["description"],
                    "entity": entity,
                    "confidence": "high",
                }

    return {
        "name": "unknown",
        "description": "Could not classify intent",
        "entity": None,
        "confidence": "low",
    }


def _extract_entity(message: str, trigger_keyword: str) -> str | None:
    """Extract the entity (e.g. project name) that follows a trigger keyword."""
    idx = message.find(trigger_keyword)
    if idx == -1:
        return None
    after = message[idx + len(trigger_keyword):].strip()
    # Remove common filler words
    after = re.sub(r"^(the|a|an|my|our)\s+", "", after).strip()
    # Take first meaningful phrase (up to punctuation or 5 words)
    words = after.split()[:5]
    entity = " ".join(words).rstrip("?.!,")
    return entity if entity else None
