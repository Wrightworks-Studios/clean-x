"""Batched AI translation API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import get_current_user
from ..config import Settings
from ..crypto import CryptoManager
from ..db import Database
from ..digest_llm import DigestLLMClient, DigestLLMError
from ..models import TranslateBatchRequest
from ..translation import translate_tweet_batch

router = APIRouter(prefix="/api/translate", tags=["translation"])


@router.post("/batch")
async def translate_batch(
    body: TranslateBatchRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    db: Database = request.app.state.db
    settings: Settings = request.app.state.settings
    crypto: CryptoManager = request.app.state.crypto
    llm_client: DigestLLMClient = request.app.state.digest_llm

    try:
        return await translate_tweet_batch(
            settings=settings,
            db=db,
            crypto=crypto,
            llm_client=llm_client,
            user=user,
            tweet_ids=body.tweet_ids,
            target_lang=body.target_lang,
            force_single=body.force_single,
        )
    except DigestLLMError as exc:
        raise HTTPException(
            status_code=exc.status_code or status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
