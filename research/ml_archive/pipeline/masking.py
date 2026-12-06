"""Entity masking and diagnostic-leakage sanitization for AEGIS ML v1.0."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

KNOWN_SERVICES: Tuple[str, ...] = (
    "payment-gateway-adapter",
    "email-template-renderer",
    "notification-service",
    "registration-api",
    "inventory-service",
    "monitoring-agent",
    "apache-service",
    "checkout-api",
    "ssh-service",
)

SERVICE_PROSE_ALIASES: Tuple[str, ...] = (
    "university registration portal",
    "registration portal",
    "apache web server",
    "checkout api",
)

KNOWN_ACTORS: Tuple[str, ...] = (
    "ci-bot",
    "platform-ops",
    "netops",
    "secops",
    "devops",
)

# Clauses that reveal causal root cause, recommended remediation, or dataset provenance
DIAGNOSTIC_CLAUSE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "causal_change_attribution",
        re.compile(
            r"(?:immediately\s+)?following\s+(?:deployment|deploy|config(?:uration)?\s+change|release|update)\b[^.]*\.?",
            re.IGNORECASE,
        ),
    ),
    (
        "causal_config_conclusion",
        re.compile(
            r"(?:second|recent|new)\s+config(?:uration)?\s+change\s+(?:reducing|disabling|modifying|breaking)\b[^.]*\.?",
            re.IGNORECASE,
        ),
    ),
    (
        "negative_deploy_conclusion",
        re.compile(
            r"\bno\s+deploy(?:ment)?s?\s+in\s+the\s+past\s+\d+\s*(?:hours?|hrs?|minutes?|mins?)\b[^.]*\.?",
            re.IGNORECASE,
        ),
    ),
    (
        "fault_localization",
        re.compile(
            r"\btraced\s+to\s+[A-Za-z0-9_.$()]+\.?",
            re.IGNORECASE,
        ),
    ),
    (
        "recurrence_diagnosis",
        re.compile(
            r"\brecurrence\s+of\s+earlier\s+[^.]*\bpattern\b[^.]*\.?",
            re.IGNORECASE,
        ),
    ),
    (
        "remediation_prescription",
        re.compile(
            r"\b(?:service\s+)?(?:restart|rollback|revert(?:\s+config)?|scale\s+down)\s+(?:required|recommended|needed)\b[^.]*\.?",
            re.IGNORECASE,
        ),
    ),
    (
        "synthetic_banner",
        re.compile(r"\bSYNTHETIC\s+STRESS\s+TEST\s*:?\s*", re.IGNORECASE),
    ),
    (
        "dataset_meta_phrase",
        re.compile(r"\bwith\s+\d+[kKmM]?\s+log\s+dataset\b", re.IGNORECASE),
    ),
    (
        "explicit_root_cause_phrase",
        re.compile(r"\broot\s+cause\s*(?:is|:)\s*[^.]*\.?", re.IGNORECASE),
    ),
)

# Pre-diagnosed tokens that sometimes appear in alert_name
DIAGNOSTIC_TITLE_REPLACEMENTS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"db-pool-exhausted", re.IGNORECASE), "error-spike"),
    (re.compile(r"bruteforce", re.IGNORECASE), "rate-spike"),
)

# Residual fail-closed patterns verified on model-safe features
RESIDUAL_DIAGNOSTIC_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("residual_following_change", re.compile(r"\bfollowing\s+(?:deployment|config(?:uration)?\s+change)\b", re.IGNORECASE)),
    ("residual_traced_to", re.compile(r"\btraced\s+to\b", re.IGNORECASE)),
    ("residual_restart_required", re.compile(r"\b(?:restart|rollback|revert)\s+(?:required|recommended)\b", re.IGNORECASE)),
    ("residual_recurrence_pattern", re.compile(r"\brecurrence\s+of\s+earlier\b", re.IGNORECASE)),
    ("residual_synthetic_marker", re.compile(r"\bsynthetic\s+stress\s+test\b|\blog\s+dataset\b", re.IGNORECASE)),
    ("residual_no_deploy_conclusion", re.compile(r"\bno\s+deploy(?:ment)?s?\s+in\s+the\s+past\b", re.IGNORECASE)),
    ("residual_title_diagnosis", re.compile(r"(?:db-pool-exhausted|bruteforce)", re.IGNORECASE)),
)

_RE_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_RE_ISO_TS = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b")
_RE_APACHE_TS = re.compile(r"\[[A-Z][a-z]{2}\s+[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+\d{4}\]")
_RE_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_RE_DASHED_IP = re.compile(r"\bcustomer-(?:\d{1,3}-){3}\d{1,3}\b[^\s]*", re.IGNORECASE)
_RE_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
_RE_REQ_ID = re.compile(r"\bREQ-\d+\b")
_RE_USER_ID = re.compile(r"\b(?:U-\d+|u\d{3,})\b")
_RE_CHANGE_ID = re.compile(r"\b(?:DEPLOY|CFG|CHG|MON-AGT)-\d+\b", re.IGNORECASE)
_RE_INCIDENT_ID = re.compile(r"\b(?:IR-\d+|HIST-\d+|STRESS-[A-Z0-9-]+)\b", re.IGNORECASE)
_RE_TICKET = re.compile(r"\b(?:INFRA|SEC|OPS|JIRA|INC)-\d+\b", re.IGNORECASE)
_RE_PR_NUM = re.compile(r"\bPR\s*#\d+\b", re.IGNORECASE)
_RE_VERSION = re.compile(r"\bv\d+\.\d+(?:\.\d+)?\b", re.IGNORECASE)
_RE_HEX_COMMIT = re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b", re.IGNORECASE)
_RE_FILE_PATH = re.compile(r"(?:/(?:var|etc|opt|srv|usr|home|tmp|api)[A-Za-z0-9_.\-/]*|src/[A-Za-z0-9_.\-/]+)")
_RE_EMAIL_OR_USER_KV = re.compile(r"\b(?:by|user)=[A-Za-z0-9_.-]+\b", re.IGNORECASE)
_RE_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\b")


@dataclass(frozen=True)
class SanitizedAlertResult:
    sanitized_title: str
    symptom_summary: str
    stripped_diagnostic_clauses: List[str]
    leakage_flags: List[str]
    masked_entity_types: List[str]


def mask_entities(
    text: str,
    *,
    service_name: Optional[str] = None,
    incident_id: Optional[str] = None,
    extra_services: Optional[Iterable[str]] = None,
    mask_numbers: bool = True,
) -> Tuple[str, List[str]]:
    """Mask identifying infrastructure/operator tokens while preserving signal semantics."""
    out = text or ""
    masked: List[str] = []

    def _sub(pattern: re.Pattern[str], repl: str, tag: str) -> None:
        nonlocal out
        new_out, count = pattern.subn(repl, out)
        if count > 0 and tag not in masked:
            masked.append(tag)
        out = new_out

    _sub(_RE_URL, "<url>", "url")
    _sub(_RE_ISO_TS, "<timestamp>", "timestamp")
    _sub(_RE_APACHE_TS, "[<timestamp>]", "timestamp")
    _sub(_RE_DASHED_IP, "<host>", "host")
    _sub(_RE_IPV4, "<ip>", "ip")
    _sub(_RE_UUID, "<uuid>", "uuid")
    _sub(_RE_REQ_ID, "<req_id>", "req_id")
    _sub(_RE_USER_ID, "<user_id>", "user_id")
    _sub(_RE_CHANGE_ID, "<change_id>", "change_id")

    if incident_id:
        _sub(re.compile(re.escape(incident_id), re.IGNORECASE), "<incident_id>", "incident_id")
    _sub(_RE_INCIDENT_ID, "<incident_id>", "incident_id")
    _sub(_RE_TICKET, "<ticket>", "ticket")
    _sub(_RE_PR_NUM, "<pr>", "pr")

    services: List[str] = []
    for candidate in [service_name, *(extra_services or ()), *KNOWN_SERVICES]:
        if candidate and candidate.strip() and candidate.strip() not in services:
            services.append(candidate.strip())
    for pat, repl in DIAGNOSTIC_TITLE_REPLACEMENTS:
        _sub(pat, repl, "title_diagnosis")

    for pat_svc in sorted(services, key=len, reverse=True):
        svc = pat_svc
        _sub(re.compile(re.escape(svc), re.IGNORECASE), "<service>", "service_name")
        # Also mask space-separated variant of hyphenated service names (e.g. "checkout api")
        spaced = svc.replace("-", " ")
        if spaced != svc:
            _sub(re.compile(rf"\b{re.escape(spaced)}\b", re.IGNORECASE), "<service>", "service_name")

    for alias in SERVICE_PROSE_ALIASES:
        _sub(re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE), "<service>", "service_name")

    # Mask common sshd daemon prefix variants safely as service token
    _sub(re.compile(r"\bsshd\b", re.IGNORECASE), "<service>", "service_name")

    for actor in KNOWN_ACTORS:
        _sub(re.compile(rf"\b{re.escape(actor)}\b", re.IGNORECASE), "<actor>", "actor")

    _sub(_RE_EMAIL_OR_USER_KV, "user=<actor>", "actor")
    _sub(_RE_FILE_PATH, "<path>", "path")
    _sub(_RE_VERSION, "<version>", "version")
    _sub(_RE_HEX_COMMIT, "<commit>", "git_commit")

    if mask_numbers:
        _sub(_RE_NUMBER, "<num>", "numeric_values")

    out = re.sub(r"\s+", " ", out).strip()
    return out, masked


def sanitize_alert(
    raw_alert_name: str,
    raw_description: str,
    *,
    service_name: Optional[str] = None,
    incident_id: Optional[str] = None,
) -> SanitizedAlertResult:
    """Strip diagnostic/root-cause/remediation clauses and mask identifiers from alert text."""
    title = raw_alert_name or ""
    leakage_flags: List[str] = []
    stripped_clauses: List[str] = []

    for pat, repl in DIAGNOSTIC_TITLE_REPLACEMENTS:
        if pat.search(title):
            leakage_flags.append(f"title_diagnosis:{pat.pattern}")
            stripped_clauses.append(pat.search(title).group(0))  # type: ignore[union-attr]
            title = pat.sub(repl, title)

    sanitized_title, title_masked = mask_entities(
        title,
        service_name=service_name,
        incident_id=incident_id,
        mask_numbers=False,
    )

    desc = raw_description or ""
    for tag, pat in DIAGNOSTIC_CLAUSE_PATTERNS:
        for match in pat.finditer(desc):
            clause = match.group(0).strip()
            if clause:
                stripped_clauses.append(clause)
                leakage_flags.append(f"{tag}:{clause[:80]}")
        desc = pat.sub(" ", desc)

    desc = re.sub(r"\s+([.,;:])", r"\1", desc)
    desc = re.sub(r"[.\s]{2,}", ". ", desc).strip(" .")
    if desc and not desc.endswith("."):
        desc += "."

    symptom_summary, desc_masked = mask_entities(
        desc,
        service_name=service_name,
        incident_id=incident_id,
        mask_numbers=True,
    )
    if not symptom_summary:
        symptom_summary = "Anomalous metric threshold exceedance reported for <service>."

    masked_types = sorted(set(title_masked) | set(desc_masked))
    return SanitizedAlertResult(
        sanitized_title=sanitized_title,
        symptom_summary=symptom_summary,
        stripped_diagnostic_clauses=stripped_clauses,
        leakage_flags=leakage_flags,
        masked_entity_types=masked_types,
    )


def detect_diagnostic_leakage(text: str) -> List[str]:
    """Fail-closed detector verifying no diagnostic or dataset leakage remains in safe text."""
    if not text:
        return []
    hits: List[str] = []
    for name, pat in RESIDUAL_DIAGNOSTIC_PATTERNS:
        if pat.search(text):
            hits.append(name)
    return hits


def detect_unmasked_identifiers(
    text: str,
    *,
    service_raw: Optional[str] = None,
    incident_id: Optional[str] = None,
) -> List[str]:
    """Verify raw service names, incident IDs, IPs, URLs, and change/ticket IDs are absent."""
    if not text:
        return []
    hits: List[str] = []
    if service_raw and re.search(re.escape(service_raw), text, re.IGNORECASE):
        hits.append(f"raw_service:{service_raw}")
    if incident_id and re.search(re.escape(incident_id), text, re.IGNORECASE):
        hits.append(f"raw_incident_id:{incident_id}")
    if _RE_IPV4.search(text):
        hits.append("raw_ipv4")
    if _RE_URL.search(text):
        hits.append("raw_url")
    if _RE_CHANGE_ID.search(text):
        hits.append("raw_change_id")
    if _RE_TICKET.search(text):
        hits.append("raw_ticket")
    return hits
