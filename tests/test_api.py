from fastapi.testclient import TestClient

from backend import config
from backend.db import one
from backend.main import app
from backend.pipeline import ingest
from backend.sources import Item


def test_remote_api_requires_token(monkeypatch):
    with TestClient(app) as client:
        assert client.get('/api/dashboard', headers={'host': 'public.example'}).status_code == 403
        monkeypatch.setattr(config, 'API_TOKEN', 'test-secret')
        assert client.get('/api/dashboard').status_code == 401
        assert client.get('/api/dashboard', headers={'authorization': 'Bearer test-secret'}).status_code == 200


def test_cross_origin_mutations_rejected():
    with TestClient(app) as client:
        assert client.post('/api/collect', json={}, headers={'origin': 'https://untrusted.example'}).status_code == 403


def test_claim_cannot_cite_another_event_and_changes_have_history():
    with TestClient(app) as client:
        ingest('manual', [Item('杭州某学校食品检查公告', 'https://example.org/1'), Item('深圳某医院消防应急演练', 'https://example.org/2')])
        event_id = one('SELECT id FROM events ORDER BY id')['id']
        doc_id = one('SELECT id FROM documents WHERE event_id=?', (event_id,))['id']
        other_id = one('SELECT id FROM documents WHERE event_id!=?', (event_id,))['id']
        data = {'statement': '需要核实的具体主张', 'status': '有证据支持', 'evidence_ids': [other_id]}
        assert client.post(f'/api/events/{event_id}/claims', json=data).status_code == 422
        data['evidence_ids'] = [doc_id]
        created = client.post(f'/api/events/{event_id}/claims', json=data).json()
        data['status'] = '存在冲突'
        assert client.patch('/api/claims/' + str(created['id']), json=data).status_code == 200
        assert one('SELECT COUNT(*) n FROM claim_history')['n'] == 2


def test_board_rejects_foreign_nodes_and_persists_positions():
    with TestClient(app) as client:
        _, ids = ingest('manual', [Item('白板关联的真实材料', 'https://example.org/1')])
        event_id = next(iter(ids))
        doc_id = one('SELECT id FROM documents')['id']
        assert client.patch(f'/api/events/{event_id}/board', json={'positions': {'999': {'x': 10, 'y': 10}}}).status_code == 422
        assert client.patch(f'/api/events/{event_id}/board', json={'positions': {str(doc_id): {'x': 12, 'y': 35}}}).status_code == 200
        assert client.get(f'/api/events/{event_id}').json()['board_layout'][str(doc_id)]['x'] == 12


def test_manual_links_do_not_trigger_server_side_requests():
    with TestClient(app) as client:
        assert client.post('/api/import', json={'title': '非法链接不能成为证据', 'url': 'javascript:alert(1)'}).status_code == 422
        result = client.post('/api/import', json={'title': '人工补录测试材料', 'url': 'https://example.org/1', 'content': '补录正文'})
        assert result.status_code == 200
        doc = one('SELECT id FROM documents')
        assert client.post(f'/api/documents/{doc["id"]}/fetch').status_code == 400


def test_split_and_merge_preserve_documents_and_audit_history():
    from backend.db import rows
    with TestClient(app) as client:
        _, ids = ingest('manual', [Item('原事件第一份材料标题', 'https://example.org/1')])
        eid = next(iter(ids))
        ingest('manual', [Item('误归并材料需要另立事件', 'https://example.org/2')], eid)
        doc_id = rows('SELECT id FROM documents ORDER BY id DESC')[0]['id']
        split = client.post(f'/api/events/{eid}/split', json={'title': '新的独立事件名称', 'document_ids': [doc_id]})
        assert split.status_code == 200
        new_eid = split.json()['event_id']
        assert one('SELECT COUNT(*) n FROM documents')['n'] == 2
        assert one('SELECT event_id FROM documents WHERE id=?', (doc_id,))['event_id'] == new_eid
        assert len(client.get(f'/api/events/{eid}').json()['changes']) == 1
        merge = client.post(f'/api/events/{new_eid}/merge', json={'target_event_id': eid})
        assert merge.status_code == 200
        assert one('SELECT COUNT(*) n FROM documents WHERE event_id=?', (eid,))['n'] == 2
        assert one('SELECT COUNT(*) n FROM events')['n'] == 2  # Original event metadata is preserved.
        assert one('SELECT COUNT(*) n FROM event_changes')['n'] == 4


def test_split_cannot_move_all_evidence_or_invalidate_current_claim():
    with TestClient(app) as client:
        _, ids = ingest('manual', [Item('用于引用的原始材料标题', 'https://example.org/1')])
        eid = next(iter(ids))
        doc_id = one('SELECT id FROM documents')['id']
        assert client.post(f'/api/events/{eid}/split', json={'title': '新事件材料不能全移走', 'document_ids': [doc_id]}).status_code == 422
        ingest('manual', [Item('留在原事件的补充材料', 'https://example.org/2')], eid)
        client.post(f'/api/events/{eid}/claims', json={'statement': '主张需要保留有效引用', 'status': '有证据支持', 'evidence_ids': [doc_id]})
        assert client.post(f'/api/events/{eid}/split', json={'title': '应被阻止的拆分操作', 'document_ids': [doc_id]}).status_code == 422


def test_built_frontend_module_has_browser_compatible_mime():
    import re
    import pytest
    from backend.main import dist
    if not dist.exists():
        pytest.skip('Build frontend to verify production asset serving')
    with TestClient(app) as client:
        page = client.get('/')
        assert page.status_code == 200
        script = re.search(r'src="(/assets/[^\"]+\.js)"', page.text)
        assert script
        response = client.get(script[1])
        assert response.status_code == 200
        assert response.headers['content-type'].startswith(('text/javascript', 'application/javascript'))
