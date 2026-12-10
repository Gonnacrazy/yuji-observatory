import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')


def env_int(name: str, default: int, minimum: int = 1) -> int:
    return max(minimum, int(os.getenv(name, str(default))))


DB_PATH = Path(os.getenv('DATABASE_PATH', str(ROOT / 'data' / 'yuji.db')))
if not DB_PATH.is_absolute():
    DB_PATH = ROOT / DB_PATH
API_TOKEN = os.getenv('API_TOKEN', '')
COLLECTOR_ENABLED = os.getenv('COLLECTOR_ENABLED', 'true').lower() == 'true'
COLLECT_INTERVAL = env_int('COLLECT_INTERVAL_SECONDS', 600, 120)
DAILY_BUDGET = env_int('DAILY_TOKEN_BUDGET', 100000)
TASK_BUDGET = env_int('PER_TASK_TOKEN_BUDGET', 10000)
MAX_OUTPUT = env_int('LLM_MAX_OUTPUT_TOKENS', 1000, 128)
LLM_BASE = os.getenv('LLM_BASE_URL', '').rstrip('/')
LLM_KEY = os.getenv('LLM_API_KEY', '')
LLM_MODEL = os.getenv('LLM_MODEL', '')
PROXY = os.getenv('OUTBOUND_PROXY', '') or None
