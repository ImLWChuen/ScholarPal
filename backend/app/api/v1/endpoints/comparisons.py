from __future__ import annotations

from collections.abc import Callable, Coroutine
from math import isfinite
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, require_student
from app.domain.comparison.schemas import (
    ComparisonAddItemRequest,
    ComparisonBoardReplaceRequest,
    ComparisonBoardResponse,
    ComparisonConflictResponse,
    ComparisonCostInput,
    ComparisonErrorResponse,
    ComparisonItemRef,
    ComparisonItemType,
    ComparisonMatrixRequest,
    ComparisonMatrixResponse,
)
from app.domain.profile_preparation.models import User
from app.services.comparison_service import (
    ComparisonConflictError,
    ComparisonItemNotFoundError,
    comparison_service,
)


class ComparisonRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handle_comparison(request: Request) -> Response:
            try:
                response = await handle(request)
            except ComparisonItemNotFoundError as exc:
                response = JSONResponse(status_code=404, content={"detail": str(exc)})
            except ComparisonConflictError as exc:
                response = JSONResponse(
                    status_code=409,
                    content={
                        "detail": {
                            "code": exc.code,
                            "message": exc.message,
                            "max_items": exc.max_items,
                            "current_items": [
                                item.model_dump(mode="json") for item in (exc.current_items or [])
                            ],
                        }
                    },
                )
            except HTTPException as exc:
                response = JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            except RequestValidationError as exc:
                # Validation details may contain the original non-finite JSON number.
                response = JSONResponse(
                    status_code=422,
                    content={
                        "detail": jsonable_encoder(
                            exc.errors(),
                            custom_encoder={float: lambda x: x if isfinite(x) else str(x)},
                        )
                    },
                )
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle_comparison


router = APIRouter(route_class=ComparisonRoute)
Student = Annotated[User, Depends(require_student)]
Database = Annotated[AsyncSession, Depends(get_db)]
CostQuery = Annotated[ComparisonCostInput, Query()]


_NOT_FOUND_RESPONSE: dict[int | str, dict[str, Any]] = {
    404: {"model": ComparisonErrorResponse, "description": "Referenced comparison item not found"},
}
_ADD_ITEM_RESPONSES: dict[int | str, dict[str, Any]] = {
    **_NOT_FOUND_RESPONSE,
    409: {
        "model": ComparisonConflictResponse,
        "description": "Comparison board is full or item already exists on the board",
    },
}


@router.get("/current", response_model=ComparisonBoardResponse)
async def get_current(
    current_user: Student, db: Database, cost: CostQuery
) -> ComparisonBoardResponse:
    return await comparison_service.get_current(db, current_user.id, cost)


@router.put("/current", response_model=ComparisonBoardResponse, responses=_NOT_FOUND_RESPONSE)
async def replace_current(
    body: ComparisonBoardReplaceRequest, current_user: Student, db: Database
) -> ComparisonBoardResponse:
    return await comparison_service.replace_board(db, current_user.id, body)


@router.post(
    "/current/items", response_model=ComparisonBoardResponse, responses=_ADD_ITEM_RESPONSES
)
async def add_item(
    body: ComparisonAddItemRequest, current_user: Student, db: Database
) -> ComparisonBoardResponse:
    return await comparison_service.add_or_replace_item(db, current_user.id, body)


@router.delete(
    "/current/items/{item_type}/{item_id}",
    response_model=ComparisonBoardResponse,
    responses=_NOT_FOUND_RESPONSE,
)
async def remove_item(
    item_type: ComparisonItemType,
    item_id: Annotated[str, Path(min_length=1, max_length=128)],
    current_user: Student,
    db: Database,
    cost: CostQuery,
) -> ComparisonBoardResponse:
    try:
        target = ComparisonItemRef(item_type=item_type, item_id=item_id)
    except ValidationError as exc:
        raise RequestValidationError(
            [{**error, "loc": ("path", "item_id")} for error in exc.errors()]
        ) from exc
    return await comparison_service.remove_item(db, current_user.id, target, cost)


@router.post("/matrix", response_model=ComparisonMatrixResponse, responses=_NOT_FOUND_RESPONSE)
async def build_matrix(
    body: ComparisonMatrixRequest, current_user: Student, db: Database
) -> ComparisonMatrixResponse:
    return await comparison_service.build_matrix(db, current_user.id, body)
