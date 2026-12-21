"""
Shared domain enums for ScholarPal.
Single source of truth for API models, business logic, and generated TypeScript types.
"""

from enum import Enum


class RequirementOutcome(str, Enum):
    """
    Outcome for an individual requirement evaluation.
    Rule 2: Derived strictly from deterministic rules; never an LLM.
    """

    SATISFIED = "satisfied"
    UNMET = "unmet"
    UNRESOLVED = "unresolved"


class UnresolvedReason(str, Enum):
    """Machine-readable reason for a requirement that cannot be decided safely."""

    MISSING_STUDENT_DATA = "missing_student_data"
    SUBJECTIVE = "subjective"
    UNSUPPORTED_REQUIREMENT = "unsupported_requirement"
    MALFORMED_REQUIREMENT = "malformed_requirement"
    NOT_COMPARABLE = "not_comparable"
    NO_REQUIREMENTS = "no_requirements"


class OverallEligibility(str, Enum):
    """
    Overall student eligibility result for a scholarship.
    Rule 2: Derived strictly from deterministic rules; never an LLM.
    """

    DOES_NOT_MEET = "Does not meet recorded requirements"
    NEEDS_CLARIFICATION = "Needs clarification"
    MEETS_REQUIREMENTS = "Meets recorded requirements"


class ApplicationStage(str, Enum):
    """
    Student application pipeline stages.
    Rule 7: Student submits on provider portals; ScholarPal never auto-submits.
    """

    SAVED = "Saved"
    PREPARING = "Preparing"
    SUBMITTED = "Submitted"
    INTERVIEW = "Interview"
    OFFERED = "Offered"
    UNSUCCESSFUL = "Unsuccessful"
    WITHDRAWN = "Withdrawn"


class VersionStatus(str, Enum):
    """Review lifecycle status for scholarship version snapshots."""

    DRAFT = "draft"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    DEFERRED = "deferred"
    ARCHIVED = "archived"


class EvidenceLabel(str, Enum):
    """
    Jev evidence verification label for extracted scholarship requirements.
    Rule 3: Jev results assist the administrator and never auto-publish.
    """

    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNCLEAR = "unclear"


class StudyLevel(str, Enum):
    """Standardized academic study levels in Malaysian higher education."""

    SECONDARY = "Secondary"
    PRE_UNIVERSITY = "Pre-University"
    UNDERGRADUATE = "Undergraduate"
    POSTGRADUATE = "Postgraduate"


class UserRole(str, Enum):
    """User access control roles."""

    STUDENT = "student"
    ADMINISTRATOR = "administrator"


class FreshnessStatus(str, Enum):
    """
    Scholarship data freshness status.
    Rule 4: Stale scholarship data is worse than no data.
    """

    FRESH = "fresh"
    VERIFIED = "verified"
    STALE = "stale"
    UNCERTAIN = "uncertain"


class ScholarshipStatus(str, Enum):
    """Current portal availability status for a scholarship."""

    OPEN = "open"
    CLOSED = "closed"
    UPCOMING = "upcoming"


class DeadlineType(str, Enum):
    """Explicit classification of a scholarship deadline (never fake unknown dates)."""

    FIXED = "fixed"
    ROLLING = "rolling"
    UNKNOWN = "unknown"


class ApplicationStatus(str, Enum):
    """Effective application intake lifecycle status computed in Asia/Kuala_Lumpur (MYT)."""

    OPEN = "open"
    UPCOMING = "upcoming"
    CLOSED = "closed"
    ROLLING = "rolling"
    UNKNOWN = "unknown"


class RecordOrigin(str, Enum):
    """Provenance origin separating live crawled records from manual, historical, or demo data."""

    LIVE_CRAWL = "live_crawl"
    MANUAL_ADMIN = "manual_admin"
    HISTORICAL = "historical"
    DEMO = "demo"


class RetrievalStatus(str, Enum):
    """Crawl/retrieval execution status."""

    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"


class CrawlMode(str, Enum):
    """Operational crawl mode for a configured scholarship portal source."""

    AUTOMATED = "automated"
    MANUAL_IMPORT_ONLY = "manual_import_only"


class CrawlOutcome(str, Enum):
    """Granular crawl and retrieval outcome taxonomy for Source Health observability."""

    SUCCESS_WITH_ITEMS = "success_with_items"
    SUCCESS_NO_CHANGE = "success_no_change"
    EMPTY_UNEXPECTED = "empty_unexpected"
    BLOCKED_403 = "blocked_403"
    TIMEOUT = "timeout"
    PARSE_ERROR = "parse_error"
    NETWORK_ERROR = "network_error"
