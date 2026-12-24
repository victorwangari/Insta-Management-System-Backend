from flask import request

from app.extensions import db
from app.models import AuditLog


def record_audit(
    actor_id,
    action,
    entity_type,
    entity_id,
    before_data=None,
    after_data=None,
    metadata=None,
):
    entry = AuditLog(
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_data=before_data,
        after_data=after_data,
        metadata_json=metadata,
        request_id=request.headers.get("X-Request-ID"),
    )

    db.session.add(entry)
    return entry
