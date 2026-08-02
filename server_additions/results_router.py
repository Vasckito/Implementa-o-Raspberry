# -*- coding: utf-8 -*-
"""
Router FastAPI para o servidor VascoCloud (NAO faz parte do codigo do Pi).

Recebe os relatorios de inferencia enviados pelos dispositivos e guarda cada um
em `_data/results/<device_id>/<timestamp>.json`.

A autenticacao reutiliza a dependencia ja existente no servidor (a mesma que
protege os endpoints de secure.py) — aqui apenas se declara a dependencia.
Ajustar o import abaixo ao nome real usado no projecto.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import json
import re

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam
from pydantic import BaseModel, Field

# Dependencia de autenticacao ja existente no VascoCloud (valida o X-API-Key).
# O nome/caminho pode variar: em secure.py costuma chamar-se verify_api_key.
from app.api.v3.secure import verify_api_key  # type: ignore

router = APIRouter(prefix="/devices", tags=["results"])

RESULTS_DIR = Path("_data/results")
SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


class Detection(BaseModel):
    timestamp: Optional[str] = None
    frame: Optional[int] = None
    class_id: Optional[int] = None
    conf: Optional[float] = None
    bbox: Optional[List[float]] = None

    model_config = {"extra": "allow"}


class ResultsReport(BaseModel):
    device_id: str
    run_id: str
    reported_at: Optional[str] = None
    summary: Dict[str, Any] = Field(default_factory=dict)
    detections: List[Detection] = Field(default_factory=list)


@router.post("/{device_id}/results", status_code=201)
async def submit_results(
    report: ResultsReport,
    device_id: str = PathParam(...),
    _auth=Depends(verify_api_key),
):
    """Recebe o relatorio de uma sessao de inferencia de um dispositivo."""
    if not SAFE_ID.match(device_id):
        raise HTTPException(status_code=400, detail="device_id invalido")

    if report.device_id != device_id:
        raise HTTPException(
            status_code=400,
            detail="device_id do corpo nao corresponde ao do caminho",
        )

    received_at = datetime.now(timezone.utc)
    # O run_id vem do dispositivo: nunca usar directamente como nome de ficheiro.
    run_id = report.run_id if SAFE_ID.match(report.run_id or "") else "sem_run_id"
    filename = f"{received_at.strftime('%Y%m%dT%H%M%S%fZ')}_{run_id}.json"

    device_dir = RESULTS_DIR / device_id
    device_dir.mkdir(parents=True, exist_ok=True)

    stored = report.model_dump()
    stored["received_at"] = received_at.isoformat()

    target = device_dir / filename
    with open(target, "w", encoding="utf-8") as f:
        json.dump(stored, f, indent=2, ensure_ascii=False)

    return {
        "status": "stored",
        "device_id": device_id,
        "run_id": report.run_id,
        "detections": len(report.detections),
        "stored_at": str(target),
    }


@router.get("/{device_id}/results", dependencies=[Depends(verify_api_key)])
async def list_results(device_id: str = PathParam(...), limit: int = 50):
    """Lista os relatorios ja recebidos de um dispositivo (mais recentes primeiro)."""
    if not SAFE_ID.match(device_id):
        raise HTTPException(status_code=400, detail="device_id invalido")

    device_dir = RESULTS_DIR / device_id
    if not device_dir.exists():
        return {"device_id": device_id, "count": 0, "results": []}

    files = sorted(device_dir.glob("*.json"), reverse=True)[:limit]
    return {
        "device_id": device_id,
        "count": len(files),
        "results": [f.name for f in files],
    }
