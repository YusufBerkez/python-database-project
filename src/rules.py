"""Meal safety rules and alert formatting."""

from src.models import (
    AllergenFinding,
    DECISION_BLOCKED,
    DECISION_CAUTION,
    DECISION_SAFE,
    SEVERITY_ANAPHYLAXIS,
    SOURCE_DIRECT,
    SOURCE_HIDDEN_TWO_HOP,
    SOURCE_TRACE,
    SafetyDecision,
    format_istanbul_time,
    now_utc_iso,
    validate_positive_id,
)
from src.notices import dispatch_notices


def standard_trace_policy(severity):
    """Block trace warnings for anaphylaxis; mark mild/severe as caution."""
    if severity == SEVERITY_ANAPHYLAXIS:
        return DECISION_BLOCKED
    return DECISION_CAUTION


def strict_trace_policy(severity):
    """Block all trace warnings regardless of severity."""
    return DECISION_BLOCKED


TRACE_POLICIES = {
    "standard": standard_trace_policy,
    "strict": strict_trace_policy,
}


def evaluate_meal_safety(repo, guest_id, food_id, policy_name="standard"):
    """Decide whether a food item is SAFE, CAUTION, or BLOCKED for a guest."""
    validate_positive_id(guest_id, "guest_id")
    validate_positive_id(food_id, "food_id")

    policy_key = policy_name.strip().lower()
    trace_policy = TRACE_POLICIES.get(policy_key)
    if trace_policy is None:
        raise ValueError("Policy must be 'standard' or 'strict'.")

    profile = repo.get_guest_profile(guest_id)
    if profile is None:
        raise ValueError(f"Guest #{guest_id} was not found.")

    food = repo.get_food(food_id)
    if food is None:
        raise ValueError(f"Food item #{food_id} was not found.")

    guest_allergies = {}
    guest_slugs = []
    for item in profile.allergies:
        guest_allergies[item.allergen_slug] = item
        guest_slugs.append(item.allergen_slug)

    direct_tags = repo.get_food_direct_allergens(food_id)
    two_hop_links = repo.get_food_two_hop_allergens(food_id)

    # Group ingredient names by allergen slug from the 2-hop links.
    ingredients_by_slug = {}
    for link in two_hop_links:
        if link.allergen_slug not in ingredients_by_slug:
            ingredients_by_slug[link.allergen_slug] = []
        if link.ingredient_name not in ingredients_by_slug[link.allergen_slug]:
            ingredients_by_slug[link.allergen_slug].append(link.ingredient_name)

    findings = []
    direct_contains_slugs = set()

    for tag in direct_tags:
        if tag.slug not in guest_allergies:
            continue
        allergy = guest_allergies[tag.slug]
        if tag.relation_type == "contains":
            direct_contains_slugs.add(tag.slug)
            evidence_list = ingredients_by_slug.get(tag.slug, [])
            if len(evidence_list) > 0:
                evidence_text = ", ".join(evidence_list)
                detail = f"Declared allergen (ingredient evidence: {evidence_text})"
            else:
                detail = "Declared allergen on food label"
            findings.append(
                AllergenFinding(
                    allergen_slug=tag.slug,
                    allergen_name=tag.name,
                    severity=allergy.severity,
                    source_type=SOURCE_DIRECT,
                    detail=detail,
                )
            )
        elif tag.relation_type == "may_contain_trace":
            detail = "Cross-contact warning (may contain traces)"
            findings.append(
                AllergenFinding(
                    allergen_slug=tag.slug,
                    allergen_name=tag.name,
                    severity=allergy.severity,
                    source_type=SOURCE_TRACE,
                    detail=detail,
                )
            )

    # Check 2-hop links (food -> ingredient -> allergen) not already on the direct label.
    reported_hidden_slugs = set()
    for link in two_hop_links:
        if link.allergen_slug not in guest_allergies:
            continue
        if link.allergen_slug in direct_contains_slugs:
            continue
        if link.allergen_slug in reported_hidden_slugs:
            continue
        reported_hidden_slugs.add(link.allergen_slug)
        allergy = guest_allergies[link.allergen_slug]
        evidence_text = ", ".join(ingredients_by_slug.get(link.allergen_slug, []))
        detail = f"Hidden 2-hop link: {food.name} -> {evidence_text} -> {link.allergen_name}"
        findings.append(
            AllergenFinding(
                allergen_slug=link.allergen_slug,
                allergen_name=link.allergen_name,
                severity=allergy.severity,
                source_type=SOURCE_HIDDEN_TWO_HOP,
                detail=detail,
            )
        )

    decision = DECISION_SAFE
    for finding in findings:
        if finding.source_type == SOURCE_DIRECT or finding.source_type == SOURCE_HIDDEN_TWO_HOP:
            decision = DECISION_BLOCKED
        elif finding.source_type == SOURCE_TRACE:
            trace_decision = trace_policy(finding.severity)
            if trace_decision == DECISION_BLOCKED:
                decision = DECISION_BLOCKED
            elif decision == DECISION_SAFE:
                decision = DECISION_CAUTION

    safe_alternatives = []
    if decision != DECISION_SAFE:
        safe_alternatives = repo.find_safe_foods_for_allergens(guest_slugs, limit=3)

    reason = summarize_findings(decision, findings, policy_key)
    next_step = build_next_step(decision, safe_alternatives)

    return SafetyDecision(
        guest=profile.guest,
        food=food,
        decision=decision,
        findings=findings,
        safe_alternatives=safe_alternatives,
        reason=reason,
        next_step=next_step,
    )


def summarize_findings(decision, findings, policy_key):
    if decision == DECISION_SAFE:
        return "No matching direct, trace, or 2-hop ingredient allergens found."
    parts = []
    for finding in findings:
        parts.append(f"{finding.allergen_name} [{finding.severity}] - {finding.detail}")
    joined = "; ".join(parts)
    if policy_key == "strict":
        return f"Strict policy applied: {joined}"
    return joined


def build_next_step(decision, safe_alternatives):
    if decision == DECISION_SAFE:
        return "Approved to plate and serve."
    alt_names = []
    for item in safe_alternatives:
        alt_names.append(f"{item.name} (#{item.id})")
    if len(alt_names) > 0:
        alt_text = ", ".join(alt_names)
    else:
        alt_text = "Consult dietitian for a custom allergen-free meal"

    if decision == DECISION_BLOCKED:
        return f"DO NOT SERVE. Replace dish with a safe alternative: {alt_text}."
    return (
        "HOLD BEFORE SERVING. Confirm no cross-contact with head chef, "
        f"or substitute: {alt_text}."
    )


def build_alert_message(decision_result, checked_at_iso):
    local_time = format_istanbul_time(checked_at_iso)
    lines = [
        f"ALERT [{decision_result.decision}] Kitchen Allergen Safety Check",
        f"Guest : #{decision_result.guest.id} {decision_result.guest.full_name} ({decision_result.guest.room_or_group})",
        f"Food  : #{decision_result.food.id} {decision_result.food.name}",
        f"Time  : {local_time}",
        "Evidence:",
    ]
    for finding in decision_result.findings:
        lines.append(
            f"  - {finding.allergen_name} ({finding.severity}): {finding.detail}"
        )
    lines.append(f"Next step: {decision_result.next_step}")
    return "\n".join(lines)


def run_and_record_check(
    repo,
    guest_id,
    food_id,
    channels,
    policy_name="standard",
    dry_run=False,
):
    """Run the safety check, save it to storage, and send alerts if needed."""
    decision_result = evaluate_meal_safety(
        repo,
        guest_id,
        food_id,
        policy_name=policy_name,
    )
    checked_at = now_utc_iso()

    if dry_run:
        return decision_result, None, []

    check_id = repo.save_safety_check(
        guest_id=decision_result.guest.id,
        food_item_id=decision_result.food.id,
        decision=decision_result.decision,
        reason=decision_result.reason,
        checked_at=checked_at,
    )

    delivery_results = []
    if decision_result.decision != DECISION_SAFE and len(channels) > 0:
        alert_text = build_alert_message(decision_result, checked_at)
        delivery_results = dispatch_notices(channels, alert_text)
        repo.save_alert_logs(check_id, delivery_results)

    return decision_result, check_id, delivery_results
