from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "RoadSide Fix API"
    app_env: str = "development"

    database_url: str

    jwt_secret_key: str
    jwt_algorithm: str = "HS256"

    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    redis_url: str = "redis://localhost:6379/0"
    sms_api_url: str | None = None
    sms_api_key: str | None = None
    otp_expiry_seconds: int = 300
    otp_resend_seconds: int = 60
    otp_max_attempts: int = 5

    razorpay_key_id: str
    razorpay_key_secret: str
    # razorpay_webhook_secret: str

    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
    )


settings = Settings()