"""Versioned synthetic coverage and line reconciliation."""

import json
from datetime import date, datetime, timedelta

from core.insurance_claims import MAX_AMOUNT_SEN
from core.scheduling import LOCAL_TZ


def today():
    return datetime.now(LOCAL_TZ).date().isoformat()


def authorization_end(admission_date, stay_days, policy_end):
    admission = date.fromisoformat(admission_date)
    return min(
        admission + timedelta(days=stay_days - 1),
        date(admission.year, 12, 31),
        date.fromisoformat(policy_end),
    ).isoformat()


def amount(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_AMOUNT_SEN:
        raise ValueError("Enter a valid MYR amount in whole sen")
    return value


def available(c, case, terms, year, clock):
    annual = lifetime = 0
    for row in c.execute(
        "SELECT k.case_id,l.content,l.valid_from,l.valid_through,l.cancelled_on,s.settlement "
        "FROM insurance_cases k JOIN insurance_letters l ON l.case_id=k.case_id "
        "LEFT JOIN insurance_claims s ON s.case_id=k.case_id "
        "WHERE k.patient_id=? AND k.policy_id=? AND k.case_id<>?",
        (case["patient_id"], case["policy_id"], case["case_id"]),
    ):
        # Settled amounts are accounted separately, once per claim.
        if row["settlement"] or row["valid_through"] < clock or row["cancelled_on"] is not None:
            continue
        reserved = json.loads(row["content"])["authorized_sen"]
        lifetime += reserved
        if row["valid_from"][:4] == year:
            annual += reserved
    for row in c.execute(
        "SELECT settlement FROM insurance_claims WHERE patient_id=? AND policy_id=? AND settlement IS NOT NULL",
        (case["patient_id"], case["policy_id"]),
    ):
        for line in json.loads(row["settlement"])["lines"]:
            lifetime += line["approved_sen"]
            if line["service_date"][:4] == year:
                annual += line["approved_sen"]
    return max(0, min(terms["annual_sen"] - annual, terms["lifetime_sen"] - lifetime))


def evaluate(c, case, application, assessment, clock):
    verification = json.loads(case["verification"])
    terms = verification["terms"]
    admission = application["admission_date"]
    remaining = available(c, case, terms, admission[:4], clock) if terms else 0
    result = evaluate_terms(verification, case["hospital"], admission, assessment, remaining)
    return {**result, "policy_version": case["policy_version"]}


def evaluate_terms(verification, hospital, admission, assessment, remaining):
    terms = verification["terms"]
    findings = []

    def check(clause, passed, evidence):
        findings.append({"clause": clause, "passed": passed, "evidence": evidence})

    member = verification["enrolled_on"]
    check(
        "membership", bool(member), "Verified synthetic member" if member else "Member reference unverified"
    )
    if terms:
        check("policy_dates", terms["start"] <= admission <= terms["end"], admission)
        check("hospitalization", terms["hospitalization"], assessment["admission_reason"])
        check(
            "waiting_period",
            bool(member)
            and (date.fromisoformat(admission) - date.fromisoformat(member)).days >= terms["waiting_days"],
            f"{terms['waiting_days']} days",
        )
        check("network", hospital in terms["network"], hospital)
        check(
            "exclusions",
            assessment["condition_code"] not in terms["exclusions"],
            assessment["condition_code"],
        )
        check(
            "preexisting",
            not assessment["preexisting"]
            or assessment["condition_code"] not in terms["preexisting_exclusions"],
            assessment["condition_code"],
        )
    check(
        "evidence",
        bool(assessment["justification"] and assessment["documents"]),
        "Justification and document references",
    )
    check(
        "medical_necessity",
        assessment["necessary"] and assessment["appropriate"],
        assessment["justification"],
    )
    missing = not findings[-2]["passed"]
    eligible = all(item["passed"] for item in findings)
    check("coverage_limits", remaining > 0, f"{remaining} sen available")
    percent = terms["copay_percent"] if terms else 0
    lines = []
    restricted = False
    for item in assessment["items"]:
        covered = bool(terms and item["code"] in terms["items"])
        copay = item["estimate_sen"] * percent // 100 if covered and eligible else 0
        net = item["estimate_sen"] - copay
        authorized = min(net, remaining) if eligible and covered else 0
        remaining -= authorized
        restricted |= authorized < net
        lines.append(
            {
                **item,
                "authorized_sen": authorized,
                "copay_sen": copay if authorized else 0,
                "clause": "covered_items"
                if not covered
                else "coverage_limits"
                if authorized < net
                else "copay",
            }
        )
    total = sum(line["authorized_sen"] for line in lines)
    outcome = (
        "additional_information_required"
        if missing
        else ("rejected" if total == 0 else "conditionally_approved" if restricted else "approved")
    )
    return {
        "outcome": outcome,
        "findings": findings,
        "lines": lines,
        "authorized_sen": total,
        "copay_percent": percent,
    }


def reconcile(c, case, items, clock):
    letters = []
    for row in c.execute(
        "SELECT * FROM insurance_letters WHERE case_id=? ORDER BY issued_at DESC", (case["case_id"],)
    ):
        letters.append((dict(row), json.loads(row["content"])))
    remaining = {}
    policy_remaining = {}
    lifetime_remaining = None
    result = []
    for item in items:
        service_date = item["service_date"]
        match = next(
            (
                (row, content)
                for row, content in letters
                if row["valid_from"] <= service_date <= row["valid_through"]
                and (row["cancelled_on"] is None or service_date < row["cancelled_on"])
            ),
            None,
        )
        billed = item["billed_sen"]
        approved = copay = 0
        reference = None
        flags = []
        if match:
            row, letter = match
            reference = row["reference"]
            line = next((line for line in letter["lines"] if line["code"] == item["item_code"]), None)
            if line and line["authorized_sen"]:
                key = reference, line["code"]
                year = service_date[:4]
                terms = letter["terms"]
                if year not in policy_remaining:
                    policy_remaining[year] = available(c, case, terms, year, clock)
                if lifetime_remaining is None:
                    lifetime_remaining = available(
                        c, case, {**terms, "annual_sen": MAX_AMOUNT_SEN}, year, clock
                    )
                cap = remaining.setdefault(key, line["authorized_sen"])
                copay = billed * letter["copay_percent"] // 100
                net = billed - copay
                approved = min(net, cap, policy_remaining[year], lifetime_remaining)
                remaining[key] -= approved
                policy_remaining[year] -= approved
                lifetime_remaining -= approved
                if billed != line["estimate_sen"]:
                    flags.append("differs_from_estimate")
                if approved < net:
                    flags.append("authorization_or_policy_limit")
            else:
                flags.append("outside_authorized_scope")
        else:
            flags.append("no_gl_for_service_date")
        result.append(
            {**item, "gl_reference": reference, "flags": flags, "maximum_sen": approved, "copay_sen": copay}
        )
    return result
