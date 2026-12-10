"""Meaningful local changes shared by follow-ups and the intelligence inbox."""
from .db import rows
from .research import material_change_candidates


def claim_state_changes(event_id, after_id=0, after_time=''):
    return rows("""WITH timeline AS (
        SELECT h.id,c.id claim_id,c.statement,h.status,h.created_at,
               lag(h.status) OVER(PARTITION BY h.claim_id ORDER BY h.id) previous
        FROM claim_history h JOIN claims c ON c.id=h.claim_id WHERE c.event_id=?
    ) SELECT * FROM timeline WHERE id>? AND created_at>=? AND
      ((previous IS NULL AND status IN ('有证据支持','有证据反驳','存在冲突')) OR previous!=status)
      ORDER BY id DESC LIMIT 15""",(event_id,after_id,after_time))


def change_candidates(event_id, after_doc=0, after_claim=0, after_time=''):
    # Bound work to recent evidence for scheduled checks.
    documents = rows("""SELECT d.id,d.title,d.url,d.collected_at,d.published_at,d.content_kind,
                         substr(d.content,1,2500) content,s.name source_name
                         FROM visible_documents d JOIN sources s ON s.id=d.source_id
                         WHERE d.event_id=? AND d.duplicate_of IS NULL
                         ORDER BY d.id DESC LIMIT 250""",(event_id,))
    return material_change_candidates(documents,after_doc), claim_state_changes(event_id,after_claim,after_time)


def flagged_changes():
    flags = rows("""SELECT f.*,coalesce(MAX(d.id),0) latest_document FROM intel_flags f
                   JOIN visible_events e ON e.id=f.event_id
                   LEFT JOIN visible_documents d ON d.event_id=e.id AND d.duplicate_of IS NULL
                   WHERE f.enabled=1 GROUP BY e.id""")
    output={}
    for flag in flags:
        eid=flag['event_id']
        material,claims=change_candidates(eid,flag['seen_document'],flag['seen_claim'])
        labels=[x['kind'] for x in material]
        if claims:
            labels.append('核验状态更新')
        if not flag['seen_document'] and flag['latest_document']:
            labels.append('首次查看')
        output[eid]={'unread':bool(labels),'update_labels':list(dict.fromkeys(labels)),
                     'latest_document':flag['latest_document'],
                     'latest_claim':max((c['id'] for c in claims),default=flag['seen_claim']),
                     'material_changes':material[:5], 'claim_changes':claims[:5]}
    return output
