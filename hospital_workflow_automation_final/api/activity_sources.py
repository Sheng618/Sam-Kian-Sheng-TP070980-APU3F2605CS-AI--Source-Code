"""SQL projections of saved activity records. All SQL identifiers are defined here."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    id: str
    timestamp: str
    actor: str
    action: str
    status: str
    category: str
    joins: str = ""
    visit: str | None = None
    linked: bool = False
    reason: str = "NULL"
    severity: str = "NULL"
    attention: str = "0"
    owner: str = "NULL"
    domain: str = "NULL"
    entity: str = "NULL"
    initiator: str = "NULL"
    where: str = "1"

    def select(self, source, table):
        visit = self.visit or ("e" if self.linked else None)
        event = (
            "e.event_id,e.event_type,"
            + (
                "COALESCE(e.correlation_id,s.correlation_id)"
                if table == "decision_logs"
                else "e.correlation_id"
            )
            + ",e.causation_id"
            if self.linked
            else "NULL,NULL,NULL,NULL"
        )
        identity = "CAST(s.sequence AS TEXT)" if self.id == "s.sequence" else self.id
        alias = "e" if table == "workflow_events" else "s"
        return f"""
            SELECT '{source}', {identity}, {self.timestamp}, {self.category},
                {self.actor}, {self.initiator}, {self.action}, {self.status},
                {f"{visit}.patient_id,{visit}.encounter_id" if visit else "NULL,NULL"}, {event},
                {self.reason}, {self.severity}, {self.attention}, {self.owner}, {self.domain}, {self.entity}
            FROM {table} {alias} {self.joins}
            WHERE {alias}.rowid <= :{table} AND ({self.where})
        """


WORKFLOW = "'workflow'"
AGENT = "'agent'"
DECISION = "'decision'"
EVENT = "JOIN workflow_events e ON e.event_id=s.event_id"
AGENT_OR_STAFF = """CASE WHEN EXISTS (SELECT 1 FROM simulation_batches b WHERE b.event_id=e.event_id)
    THEN 'system' WHEN e.event_type IN ('patient.registered','visit.started','observations.submitted',
        'lab.requested','schedule.requested','pharmacy.requested','insurance.requested') THEN 'staff'
    WHEN e.event_type GLOB 'lab.*' AND EXISTS (SELECT 1 FROM lab_history h
        WHERE h.event_id=e.event_id AND h.action IS NOT NULL) THEN 'staff'
    WHEN e.causation_id IS NOT NULL THEN 'agent' END"""
# Audit copies from the worker contain the action reason followed by its log messages.
# Staff decisions are matched only when the saved event, actor, action and reason agree.
AUDIT_UNIQUE = """
    NOT (
        s.outcome='completed' AND (
            EXISTS (SELECT 1 FROM agent_actions a
                WHERE a.event_id=s.event_id AND a.agent=s.actor AND a.action=s.action
                AND (s.reason=a.reason OR substr(s.reason,1,length(a.reason)+1)=a.reason || ' '))
            OR (s.event_id IS NOT NULL AND e.source_agent=s.actor AND s.action=CASE e.event_type
                WHEN 'patient.registered' THEN 'submit_registration'
                WHEN 'visit.started' THEN 'start_visit'
                WHEN 'observations.submitted' THEN 'submit_observations'
                WHEN 'lab.requested' THEN 'submit_lab_request'
                WHEN 'schedule.requested' THEN 'schedule_requested'
                WHEN 'pharmacy.requested' THEN 'submit_pharmacy_request'
                WHEN 'insurance.requested' THEN 'submit_insurance_request' ELSE '' END)
            OR (e.source_agent=s.actor AND (s.action=e.event_type OR s.action='request_lab_panel')
                AND EXISTS (SELECT 1 FROM lab_history h
                    WHERE h.event_id=e.event_id AND h.actor=s.actor AND h.action IS NOT NULL))
            OR (s.actor='coordinator' AND s.action IN ('lab_review_requested','lab_recollection_requested')
                AND EXISTS (SELECT 1 FROM alerts a WHERE a.event_id=s.event_id AND a.lab_review_kind=
                    CASE s.action WHEN 'lab_review_requested' THEN 'finding' ELSE 'recollection' END))
            OR (s.action IN ('alert_confirmed','alert_overridden','alert_rejected')
                AND 1=(SELECT COUNT(*) FROM staff_decisions d
                WHERE d.event_id=s.event_id AND d.actor=s.actor
                AND 'alert_' || d.decision=s.action AND d.reason=s.reason))
            OR (s.action IN ('confirm','cancel','complete','priority_proposed','priority_approved',
                'priority_rejected','schedule_requested') AND 1=(SELECT COUNT(*) FROM schedule_history h
                WHERE h.event_id=s.event_id AND h.actor=s.actor AND h.action=s.action AND h.reason=s.reason))
            OR (s.action='acknowledge_alert' AND EXISTS (
                SELECT 1 FROM alerts a WHERE a.alert_id=s.reason
                AND a.event_id=s.event_id AND a.acknowledged_by=s.actor))
            OR (s.action='transfer_alert' AND 1=(SELECT COUNT(*) FROM alert_review_commands r
                JOIN alerts a USING(alert_id)
                WHERE a.event_id=s.event_id AND r.action='transfer' AND r.actor=s.actor
                AND s.reason=r.alert_id || ': ' || r.actor || ' to ' ||
                    json_extract(r.command_payload,'$.receiving_owner') || '. ' ||
                    json_extract(r.command_payload,'$.reason')))
            OR (s.action GLOB 'handover_*' AND 1=(SELECT COUNT(*) FROM handover_history h
                WHERE h.actor=s.actor AND s.action='handover_' || h.action
                AND s.reason='Handover ' || h.handover_id || ': ' || h.reason))
            OR (s.action='handover_draft_prepared' AND 1=(SELECT COUNT(*) FROM handover_drafts h
                WHERE h.prepared_by=s.actor AND s.reason='Administrative draft ' || h.draft_id
                    || ' for encounter ' || h.encounter_id))
            OR (s.action GLOB 'pharmacy_collection_*' AND 1=(
                SELECT COUNT(*) FROM pharmacy_collection_history h
                WHERE h.actor=s.actor AND s.action='pharmacy_collection_' || h.action
                AND s.reason='Collection ' || h.collection_id || ': ' || h.reason))
            OR (s.action GLOB 'insurance_claim_*' AND 1=(
                SELECT COUNT(*) FROM insurance_claim_history h
                WHERE h.actor=s.actor AND s.action='insurance_claim_' || h.action
                AND s.reason='Claim ' || h.claim_id || ': ' || h.reason))
        )
    )
"""


def history(table, parent, key, identifier, domain, *, event="NULL", actions=False, attention="0"):
    # The latest transition represents any currently outstanding work on the object.
    current = f"""s.sequence=(SELECT MAX(h.sequence) FROM {table} h WHERE h.{key}=s.{key})"""
    handover = domain == "handover"
    action = (
        f"CASE WHEN s.action GLOB '{domain}_*' THEN s.action ELSE '{domain}_' || s.action END"
        if actions
        else f"'{domain}_' || s.status"
    )
    return Source(
        f"s.{identifier}",
        "s.recorded_at",
        "s.actor",
        action,
        (
            "CASE WHEN json_valid(s.new_state) THEN COALESCE(json_extract(s.new_state,'$.handover.status'),"
            "json_extract(s.new_state,'$.status'),s.action) ELSE s.action END"
        )
        if actions
        else "s.status",
        """CASE WHEN s.action IN ('schedule_assessed','confirm','confirmed','cancel','reject','priority_proposed',
            'priority_approved','priority_rejected','approve','approved','deny','denied')
            THEN 'decision' ELSE 'workflow' END"""
        if actions and not handover
        else WORKFLOW,
        joins=f"JOIN {parent} p ON p.{key}=s.{key} "
        + (f"LEFT JOIN workflow_events e ON e.event_id={event}" if event != "NULL" else ""),
        visit="p",
        linked=event != "NULL",
        reason="s.reason",
        attention=f"CASE WHEN {attention} AND {current} THEN 1 ELSE 0 END" if attention != "0" else "0",
        owner="p.receiving_owner" if handover else "NULL",
        domain=f"'{domain}'",
        entity=f"s.{key}",
    )


# The same normalized columns drive list, filtering and linked-record lookups.
SOURCES = {
    "workflow_events": Source(
        "e.event_id",
        "e.occurred_at",
        "e.source_agent",
        "e.event_type",
        "'submitted'",
        WORKFLOW,
        joins="LEFT JOIN failed_events f USING(event_id)",
        linked=True,
        initiator=AGENT_OR_STAFF,
        reason="COALESCE(json_extract(e.payload,'$.reason'),json_extract(e.payload,'$.result.reason'))",
        attention="CASE WHEN e.processing_status='failed' THEN f.last_failure IS NULL ELSE 0 END",
    ),
    "agent_actions": Source(
        "s.action_id",
        "s.created_at",
        "s.agent",
        "s.action",
        "s.outcome",
        AGENT,
        joins=EVENT,
        linked=True,
        reason="s.reason",
        initiator="'agent'",
    ),
    "decision_logs": Source(
        "s.log_id",
        "s.created_at",
        "s.actor",
        "s.action",
        "s.outcome",
        """CASE WHEN s.action IN ('event_failed','retry_event','login','bootstrap','create_user',
        'submit_registration','submit_observations','start_visit','set_encounter_age',
        'lab_requested','pharmacy_requested','insurance_requested','schedule_requested') OR s.action GLOB 'handover_*'
        OR s.action GLOB 'simulation_*' OR s.outcome='denied' THEN 'workflow' ELSE 'decision' END""",
        joins="LEFT JOIN workflow_events e ON e.event_id=s.event_id "
        "LEFT JOIN failed_events f ON f.event_id=s.event_id",
        linked=True,
        reason="trim(s.reason)",
        attention="""CASE WHEN s.action='event_failed' AND s.outcome='failed' AND e.processing_status='failed'
            AND s.rowid=f.last_failure
            THEN 1 ELSE 0 END""",
        domain="CASE WHEN s.action GLOB 'handover_*' THEN 'handover' WHEN s.action GLOB 'lab_*' THEN 'lab' END",
        where=AUDIT_UNIQUE,
    ),
    "risk_predictions": Source(
        "s.prediction_id",
        "s.created_at",
        "'patient_risk'",
        "'current_urgency'",
        "s.status",
        DECISION,
        joins=EVENT,
        linked=True,
        reason="s.explanation",
        severity="s.urgency",
        initiator="'agent'",
    ),
    "forecast_predictions": Source(
        "s.forecast_prediction_id",
        "s.created_at",
        "'patient_risk'",
        "'future_forecast'",
        "s.prediction_status",
        DECISION,
        joins=EVENT,
        linked=True,
        initiator="'agent'",
        reason="json_extract(s.evidence,'$.reason')",
    ),
    "alerts": Source(
        "s.alert_id",
        "s.created_at",
        "'coordinator'",
        "CASE WHEN s.lab_review_kind='recollection' THEN 'lab_recollection_requested' "
        "WHEN s.lab_severity='critical' THEN 'lab_critical_review_requested' "
        "WHEN s.lab_review_kind='finding' THEN 'lab_review_requested' ELSE 'review_requested' END",
        "'review_requested'",
        DECISION,
        joins=EVENT,
        linked=True,
        initiator="'agent'",
        reason="s.required_action",
        severity="""CASE WHEN s.lab_review_kind IS NOT NULL THEN s.lab_severity
            ELSE CASE json_extract(e.payload,'$.result.reference_rule_explanation.observed_trigger')
            WHEN 'aggregate_at_least_7' THEN 'critical' WHEN 'aggregate_5_to_6' THEN 'high'
            ELSE COALESCE(json_extract(e.payload,'$.result.urgency_label'),s.urgency) END END""",
        attention="""CASE WHEN s.status IN ('open','acknowledged')
            THEN CASE WHEN s.lab_review_kind IS NOT NULL THEN 1 ELSE
                 audit_review_attention(s.event_id,s.current_observation_id,s.forecast_prediction_id,
                 s.urgency,s.evidence) END ELSE 0 END""",
        owner="s.owner",
        domain="CASE WHEN s.lab_review_kind IS NOT NULL THEN 'lab' ELSE 'review' END",
        entity="s.alert_id",
    ),
    "staff_decisions": Source(
        "s.decision_id",
        "s.created_at",
        "s.actor",
        "CASE WHEN a.lab_review_kind IS NOT NULL THEN 'lab_review_closed' ELSE 'alert_' || s.decision END",
        "CASE WHEN a.lab_review_kind IS NOT NULL THEN 'resolved' ELSE s.decision END",
        DECISION,
        joins=EVENT + " LEFT JOIN alerts a ON a.alert_id=s.alert_id",
        linked=True,
        initiator="'staff'",
        reason="s.reason",
        severity="COALESCE(s.new_value,s.previous_value)",
        domain="CASE WHEN a.lab_review_kind IS NOT NULL THEN 'lab' ELSE 'review' END",
        entity="s.alert_id",
    ),
    # The saved acknowledgement is also present on legacy alert rows without review commands.
    "alert_acknowledgements": Source(
        "s.alert_id",
        "s.acknowledged_at",
        "s.acknowledged_by",
        "CASE WHEN s.lab_review_kind IS NOT NULL THEN 'lab_review_acknowledged' ELSE 'acknowledge_alert' END",
        "'acknowledged'",
        DECISION,
        joins=EVENT,
        linked=True,
        initiator="'staff'",
        domain="CASE WHEN s.lab_review_kind IS NOT NULL THEN 'lab' ELSE 'review' END",
        entity="s.alert_id",
        where="s.acknowledged_at IS NOT NULL",
    ),
    "alert_review_commands": Source(
        "s.command_id",
        "s.recorded_at",
        "s.actor",
        "'transfer_alert'",
        "'transferred'",
        WORKFLOW,
        joins="JOIN alerts a ON a.alert_id=s.alert_id JOIN workflow_events e ON e.event_id=a.event_id",
        linked=True,
        initiator="'staff'",
        reason="json_extract(s.command_payload,'$.reason')",
        domain="'handover'",
        entity="s.alert_id",
        where="s.action='transfer'",
    ),
    "handover_history": history(
        "handover_history",
        "handovers",
        "handover_id",
        "command_id",
        "handover",
        actions=True,
        attention="p.workflow_version=1 AND p.status IN ('pending','acknowledged') AND EXISTS "
        "(SELECT 1 FROM encounters v WHERE v.encounter_id=p.encounter_id AND v.status='open') "
        "AND audit_handover_attention(p.handover_id,p.status)",
    ),
    "handover_drafts": Source(
        "s.draft_id",
        "s.captured_at",
        "s.prepared_by",
        "'handover_draft_prepared'",
        "'saved'",
        WORKFLOW,
        visit="s",
        initiator="'staff'",
        domain="'handover'",
    ),
    "schedule_history": history(
        "schedule_history",
        "appointments",
        "appointment_id",
        "history_id",
        "schedule",
        event="COALESCE(s.event_id,p.request_event_id)",
        actions=True,
        attention="(p.status IN ('proposed','unavailable') OR EXISTS "
        "(SELECT 1 FROM schedule_priority_proposals q WHERE q.appointment_id=p.appointment_id "
        "AND q.status='pending'))",
    ),
    "lab_history": Source(
        "s.history_id",
        "s.recorded_at",
        "s.actor",
        "CASE WHEN s.action IS NOT NULL THEN e.event_type ELSE 'lab_' || s.status END",
        "s.status",
        WORKFLOW,
        joins="JOIN lab_results p ON p.result_id=s.result_id "
        "LEFT JOIN workflow_events e ON e.event_id=COALESCE(s.event_id,p.request_event_id)",
        visit="p",
        linked=True,
        reason="s.reason",
        attention="p.status='failed' AND s.sequence=(SELECT MAX(h.sequence) FROM lab_history h "
        "WHERE h.result_id=s.result_id)",
        domain="'lab'",
        entity="s.result_id",
        initiator="CASE WHEN s.action IS NOT NULL THEN 'staff' END",
    ),
    "pharmacy_history": history(
        "pharmacy_history",
        "pharmacy_checks",
        "request_id",
        "sequence",
        "pharmacy",
        event="p.event_id",
        attention="p.status IN ('unavailable','unknown','failed')",
    ),
    "insurance_history": history(
        "insurance_history",
        "insurance_checks",
        "request_id",
        "sequence",
        "insurance",
        event="p.event_id",
        attention="p.status IN ('ineligible','unknown','failed')",
    ),
    "pharmacy_collection_history": history(
        "pharmacy_collection_history",
        "pharmacy_collections",
        "collection_id",
        "command_id",
        "pharmacy_collection",
        actions=True,
        attention="p.status IN ('requested','preparing','ready')",
    ),
    "insurance_claim_history": history(
        "insurance_claim_history",
        "insurance_claims",
        "claim_id",
        "command_id",
        "insurance_claim",
        actions=True,
        attention="p.status IN ('requested','submitted')",
    ),
    "encounter_age_changes": Source(
        "s.command_id",
        "s.recorded_at",
        "s.actor",
        "'record_encounter_age'",
        "'saved'",
        WORKFLOW,
        joins="JOIN encounters p USING(encounter_id)",
        visit="p",
        initiator="'staff'",
        reason="s.reason",
    ),
    "api_responses": Source(
        "s.response_id",
        "s.received_at",
        "p.service",
        "'service_attempt'",
        "s.outcome",
        AGENT,
        joins="JOIN api_requests p USING(request_id) JOIN workflow_events e ON e.event_id=p.event_id",
        linked=True,
        initiator="'agent'",
        reason="s.failure_code",
    ),
}

TABLES = {source: "alerts" if source == "alert_acknowledgements" else source for source in SOURCES}
# The two alert views share a physical table and therefore share its watermark.
UNION = " UNION ALL ".join(spec.select(source, TABLES[source]) for source, spec in SOURCES.items())
