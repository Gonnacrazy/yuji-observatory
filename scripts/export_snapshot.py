"""Export a read-only, metadata-only snapshot for a static frontend host."""
import argparse
import json
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / '.env')

parser = argparse.ArgumentParser()
parser.add_argument('--backend', default='http://127.0.0.1:8765')
parser.add_argument('--output', default='frontend/dist/snapshot.json')
args = parser.parse_args()
token = os.getenv('API_TOKEN', '')
headers = {'Authorization': f'Bearer {token}'} if token else {}
with httpx.Client(trust_env=False, timeout=30) as client:
    response = client.get(args.backend.rstrip('/') + '/api/snapshot', headers=headers)
    response.raise_for_status()
    data = response.json()
target = Path(args.output)
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
print(f'Snapshot written: {target.resolve()}')
