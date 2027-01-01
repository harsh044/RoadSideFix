import secrets
import uuid
import json
from urllib.request import Request, urlopen

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
)
from app.dependencies.auth import get_current_user
from app.models.user import User, UserRole
from app.core.redis import redis_client
from app.core.config import settings
from app.schemas.auth import (
    RefreshRequest,
    SendOtpRequest,
    SignupRequest,
    TokenResponse,
    UserResponse,
    VerifyOtpRequest,
)


router = APIRouter(
    prefix="/api/v1/auth",
    tags=["Authentication"],
)


def find_existing_user(
    db: Session,
    phone: str,
    email: str | None,
):
    conditions = [
        User.phone == phone,
    ]

    if email:
        conditions.append(User.email == email)

    query = select(User).where(or_(*conditions))

    return db.scalar(query)


def create_user(
    db: Session,
    data: SignupRequest,
    role: UserRole,
):

    existing_user = find_existing_user(
        db,
        data.phone,
        data.email,
    )

    if existing_user:
        if existing_user.phone == data.phone:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Phone number already registered",
            )

        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user = User(
        id=uuid.uuid4(),
        name=data.name,
        email=data.email,
        phone=data.phone,
        role=role,
    )

    db.add(user)
    db.commit()
    db.refresh(user)

    return user


def normalize_phone(phone: str) -> str:
    return "".join(char for char in phone if char.isdigit())


async def send_otp_sms(phone: str, otp: str) -> None:
    if settings.sms_api_url:
        payload = json.dumps({
            "phone": phone,
            "otp": otp,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if settings.sms_api_key:
            headers["Authorization"] = f"Bearer {settings.sms_api_key}"

        request = Request(
            settings.sms_api_url,
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=10) as response:
                if response.status >= 400:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="OTP SMS delivery failed",
                    )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="OTP SMS delivery failed",
            ) from exc
        return

    if settings.app_env.lower() in {"development", "test", "local"}:
        print(f"[OTP] Phone: {phone}, OTP: {otp}")
        return

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="SMS delivery is not configured",
    )


async def verify_phone_otp(phone: str, otp: str) -> None:
    otp_key = f"otp:{phone}"
    attempts_key = f"otp_attempts:{phone}"

    stored_otp = await redis_client.get(otp_key)
    if not stored_otp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OTP has expired or has not been requested",
        )

    attempts = int(await redis_client.get(attempts_key) or 0)
    if attempts >= settings.otp_max_attempts:
        await redis_client.delete(otp_key)
        await redis_client.delete(attempts_key)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many incorrect OTP attempts",
        )

    if not secrets.compare_digest(str(stored_otp), str(otp)):
        attempts += 1
        await redis_client.set(attempts_key, attempts, ex=settings.otp_expiry_seconds)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OTP",
        )

    await redis_client.delete(otp_key)
    await redis_client.delete(attempts_key)


def issue_tokens(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(
            user_id=str(user.id),
            role=user.role.value,
        ),
        refresh_token=create_refresh_token(
            user_id=str(user.id),
        ),
    )


@router.post(
    "/customer/signup",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def customer_signup(
    data: SignupRequest,
    db: Session = Depends(get_db),
):
    phone = normalize_phone(data.phone)
    await verify_phone_otp(phone, data.otp)
    return create_user(
        db=db,
        data=data.model_copy(update={"phone": phone}),
        role=UserRole.CUSTOMER,
    )


@router.post(
    "/provider/signup",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def provider_signup(
    data: SignupRequest,
    db: Session = Depends(get_db),
):
    phone = normalize_phone(data.phone)
    await verify_phone_otp(phone, data.otp)
    return create_user(
        db=db,
        data=data.model_copy(update={"phone": phone}),
        role=UserRole.SERVICE_PROVIDER,
    )


@router.post(
    "/send-otp",
)
async def send_otp(data: SendOtpRequest):
    phone = normalize_phone(data.phone)
    resend_key = f"otp_resend:{phone}"
    otp_key = f"otp:{phone}"

    if await redis_client.exists(resend_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Please wait before requesting another OTP",
        )

    otp = f"{secrets.randbelow(1_000_000):06d}"
    await redis_client.set(otp_key, otp, ex=settings.otp_expiry_seconds)
    await redis_client.set(resend_key, "1", ex=settings.otp_resend_seconds)
    await redis_client.delete(f"otp_attempts:{phone}")
    await send_otp_sms(phone, otp)

    return {
        "message": "OTP sent successfully",
        "expires_in": settings.otp_expiry_seconds,
    }


@router.post(
    "/verify-otp",
    response_model=TokenResponse,
)
async def verify_otp(
    data: VerifyOtpRequest,
    db: Session = Depends(get_db),
):
    phone = normalize_phone(data.phone)
    await verify_phone_otp(phone, data.otp)
    user = db.scalar(select(User).where(User.phone == phone))

    if not user:
        if not data.name:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Name is required for a new user",
            )
        try:
            role = UserRole(data.role)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid user role",
            ) from exc

        if role == UserRole.ADMIN:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin accounts cannot be created through OTP login",
            )

        user = User(
            id=uuid.uuid4(),
            name=data.name,
            email=data.email,
            phone=phone,
            role=role,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    return issue_tokens(user)


@router.post(
    "/login",
    response_model=TokenResponse,
)
async def login(
    data: VerifyOtpRequest,
    db: Session = Depends(get_db),
):
    return await verify_otp(data=data, db=db)


@router.post(
    "/refresh",
    response_model=TokenResponse,
)
def refresh_token(
    data: RefreshRequest,
    db: Session = Depends(get_db),
):

    try:
        payload = decode_token(
            data.refresh_token
        )

        if payload.get("type") != "refresh":
            raise ValueError("Invalid token type")

        user_id = payload.get("sub")

        if not user_id:
            raise ValueError("Missing user ID")

        user = db.get(
            User,
            uuid.UUID(user_id),
        )

    except (ValueError, Exception):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
        )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    access_token = create_access_token(
        user_id=str(user.id),
        role=user.role.value,
    )

    new_refresh_token = create_refresh_token(
        user_id=str(user.id),
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
    )


@router.get(
    "/me",
    response_model=UserResponse,
)
def get_me(
    current_user: User = Depends(get_current_user),
):

    return current_user