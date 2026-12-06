from pydantic import ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENVIRONMENT: str = "development"
    # Segredos obrigatórios, sem nenhum valor padrão: JWT_SECRET_KEY e
    # HMAC_SECRET_KEY precisam vir do ambiente (ou do .env). Sem eles, ou
    # com menos de 32 caracteres, a aplicação falha no boot com erro claro.
    # Gere chaves fortes com `python -c "import secrets;
    # print(secrets.token_urlsafe(48))"` e nunca commite valores reais.
    JWT_SECRET_KEY: str
    HMAC_SECRET_KEY: str

    # Seed de demonstração: desativado por padrão. Só cria as contas/lotes
    # demo quando SEED_DEMO=true e ENVIRONMENT != "production". A senha das
    # contas demo vem de SEED_DEMO_PASSWORD (sem default): sem ela, o seed
    # falha em vez de usar uma senha conhecida/publicada.
    SEED_DEMO: bool = False
    SEED_DEMO_PASSWORD: str = ""

    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "leilao_verzel"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/leilao_verzel"
    DATABASE_URL_SYNC: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/leilao_verzel"

    PORT: int = 8000
    HOST: str = "0.0.0.0"
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"

    CLEVELAND_ART_API_BASE_URL: str = "https://openaccess-api.clevelandart.org/api/artworks/"
    CLEVELAND_TIMEOUT_SECONDS: int = 4

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @field_validator("JWT_SECRET_KEY", "HMAC_SECRET_KEY")
    @classmethod
    def _require_strong_secret(cls, value: str, info: ValidationInfo) -> str:
        if len(value.strip()) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"{info.field_name} deve ter pelo menos {MIN_SECRET_LENGTH} caracteres. "
                "Configure uma chave forte via variável de ambiente "
                "(ex.: python -c \"import secrets; print(secrets.token_urlsafe(48))\") "
                "e nunca commite o valor real."
            )
        return value


settings = Settings()
