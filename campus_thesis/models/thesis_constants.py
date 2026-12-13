"""Shared workflow sentinels and activity XML IDs for campus_thesis models.

Keeping these constants in a leaf module eliminates circular imports between
campus_thesis, campus_thesis_workflow, and campus_thesis_document.
"""

# Unforgeable per-process sentinel: prevents JSON-RPC callers from passing a
# truthy context flag or writing protected workflow fields directly.
_STATE_TRANSITION_TOKEN = object()

_ACT_SUPERVISOR = 'campus_thesis.mail_activity_type_thesis_supervisor'
_ACT_YUDISIUM = 'campus_thesis.mail_activity_type_yudisium_approval'
