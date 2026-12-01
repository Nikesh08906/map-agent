from __future__ import annotations

from fastapi import APIRouter, status

from app.api.deps import AuthServiceDep, CurrentDep, MetaDep, SessionDep
from app.schemas.auth import PasswordChangeIn, UserOut, UserUpdateIn
from app.services.users import UserService

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut)
async def me(current: CurrentDep) -> UserOut:
    return UserOut.model_validate(current.user)


@router.patch("/me", response_model=UserOut)
async def update_me(
    body: UserUpdateIn, current: CurrentDep, session: SessionDep, meta: MetaDep
) -> UserOut:
    user = await UserService(session).update_profile(
        current.user, display_name=body.display_name, meta=meta
    )
    return UserOut.model_validate(user)


@router.post("/me/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeIn, current: CurrentDep, service: AuthServiceDep, meta: MetaDep
) -> None:
    await service.change_password(
        current.user,
        current_password=body.current_password,
        new_password=body.new_password,
        current_session=current.claims.session_id,
        meta=meta,
    )
