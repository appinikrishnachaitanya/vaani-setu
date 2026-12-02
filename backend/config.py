from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    gemini_api_key: str = ""
    google_genai_use_vertexai: bool = False
    google_cloud_project: str = ""
    google_cloud_location: str = "us-central1"
    google_cloud_live_location: str = ""
    enable_sample_data: bool = False
    gemini_agent_model: str = "gemini-3.5-flash-lite"
    gemini_live_model: str = "gemini-2.5-flash-native-audio-preview-12-2025"
    database_url: str = "sqlite:///./backend/vaanisetu.db"
    operations_access_key: str = ""
    enterprise_agent_audience: str = ""
    enterprise_agent_service_account: str = ""

    @property
    def demo(self) -> bool:
        return not self.gemini_api_key and not self.google_genai_use_vertexai


settings = Settings()
