"""Setup -> Plan, and targeted replanning. Issue #4."""
from meal_agent.models import Issue, PantryItem, Person, Plan, WeekScope


def plan(people: list[Person], scope: WeekScope, pantry: list[PantryItem]) -> Plan:
    """Screen recipes against strict restrictions, rank, scale, consolidate ingredients."""
    raise NotImplementedError("#4")


def replan(current: Plan, issue: Issue) -> Plan:
    """Replace only issue.affected_meal_ids; keep every other meal fixed. Bump version."""
    raise NotImplementedError("#4")
