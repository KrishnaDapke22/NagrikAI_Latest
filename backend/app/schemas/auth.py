from pydantic import BaseModel, ConfigDict, EmailStr, Field
from typing import Optional
from datetime import datetime

class UserRegister(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    phone: Optional[str] = Field(default=None, max_length=50)
    role: Optional[str] = "CITIZEN"
    department_id: Optional[int] = None
    protect_identity_default: Optional[bool] = False

class AdminUserCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    phone: Optional[str] = Field(default=None, max_length=50)
    role: str = "OFFICER"
    department_id: Optional[int] = None
    protect_identity_default: bool = False

class AdminUserUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=150)
    phone: Optional[str] = Field(default=None, max_length=50)
    role: Optional[str] = None
    department_id: Optional[int] = None
    is_verified: Optional[bool] = None

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class ForgotPasswordRequest(BaseModel):
    email: EmailStr

class ResetPasswordRequest(BaseModel):
    email: EmailStr
    new_password: str

class PrivacyPreferenceUpdate(BaseModel):
    protect_identity_default: bool

class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: EmailStr
    role: str
    phone: Optional[str] = None
    avatar_url: Optional[str] = None
    is_verified: bool = True
    protect_identity_default: bool = False
    department_id: Optional[int] = None
    created_at: datetime

class AdminUserResponse(UserResponse):
    department_name: Optional[str] = None
    active_assigned_cases: int = 0

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse

class TokenData(BaseModel):
    email: Optional[str] = None
    role: Optional[str] = None
    user_id: Optional[int] = None
