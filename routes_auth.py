from fastapi import APIRouter, HTTPException, status, Depends
from models import UserCreate, LoginRequest, Token, UserResponse
from auth import (
    get_password_hash,
    verify_password,
    create_access_token,
    get_current_user_id,
)
from database import cosmos_db
from datetime import datetime
import uuid
import logging

log_handler = logging.getLogger(__name__)

auth_router = APIRouter(prefix="/auth", tags=["Authentication"])


@auth_router.post("/register", response_model=Token, status_code=status.HTTP_200_OK)
async def create_new_account(user_data: UserCreate):
    """
    Register a new user account
    """
    try:
        user_email = user_data.email
        log_handler.info(f"Registration attempt for email: {user_email}")

        existing_account = cosmos_db.get_user_by_email(user_email)
        account_exists = existing_account is not None

        if account_exists:
            log_handler.warning(f"Registration failed: Email already exists {user_email}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User with this email already exists",
            )

        new_user_id = str(uuid.uuid4())
        hashed_pwd = get_password_hash(user_data.password)
        current_time = datetime.utcnow().isoformat()

        account_document = {
            "id": new_user_id,
            "username": user_data.username,
            "email": user_email,
            "hashed_password": hashed_pwd,
            "created_at": current_time,
        }

        saved_account = cosmos_db.create_user(account_document)
        log_handler.info(f"User created successfully: {user_email}")

        jwt_token = create_access_token(
            data={"sub": new_user_id, "email": user_email}
        )

        response_data = UserResponse(
            id=saved_account["id"],
            username=saved_account["username"],
            email=saved_account["email"],
            createdAt=saved_account["created_at"],
        )

        return Token(token=jwt_token, user=response_data)

    except HTTPException:
        raise
    except ValueError as validation_err:
        log_handler.error(f"Registration validation error: {validation_err}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(validation_err)
        )
    except Exception as unexpected_err:
        log_handler.error(f"Registration error: {unexpected_err}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to register user: {str(unexpected_err)}",
        )


@auth_router.post("/login", response_model=Token, status_code=status.HTTP_200_OK)
async def authenticate_user(login_data: LoginRequest):
    """
    Authenticate user and receive access token
    """
    try:
        user_email = login_data.email
        log_handler.info(f"Login attempt for email: {user_email}")

        account_data = cosmos_db.get_user_by_email(user_email)
        account_not_found = account_data is None

        if account_not_found:
            log_handler.warning(f"Login failed: User not found for email {user_email}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        pwd_is_valid = verify_password(login_data.password, account_data["hashed_password"])
        if not pwd_is_valid:
            log_handler.warning(f"Login failed: Invalid password for email {user_email}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
            )

        account_id = account_data["id"]
        account_email = account_data["email"]

        jwt_token = create_access_token(
            data={"sub": account_id, "email": account_email}
        )

        user_info = UserResponse(
            id=account_id,
            username=account_data["username"],
            email=account_email,
            createdAt=account_data["created_at"],
        )

        log_handler.info(f"Login successful for user: {account_email}")
        return Token(token=jwt_token, user=user_info)

    except HTTPException:
        raise
    except Exception as unexpected_err:
        log_handler.error(f"Login error: {unexpected_err}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to login: {str(unexpected_err)}",
        )
