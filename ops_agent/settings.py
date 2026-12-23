from pathlib import Path

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Env(BaseSettings):
    """Endpoints and secrets from the environment or .env (Django keys are ignored)."""

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    assetflow_base_url: str = "http://127.0.0.1:8000/api/v1"
    assetflow_username: str = ""
    assetflow_password: str = ""
    assetflow_employee_username: str = ""
    assetflow_employee_password: str = ""
    assetflow_employee_code: str = ""
    groq_api_key: str = ""
    assetflow_approver_username: str = ""
    assetflow_approver_password: str = ""
    ollama_host: str = "http://localhost:11434"
    vllm_base_url: str = ""
    vllm_api_key: str = ""
    slack_bot_token: str = ""
    slack_app_token: str = ""



def load_agent_config(path=None):
    return yaml.safe_load(Path(path or ROOT / "config" / "agent.yaml").read_text())