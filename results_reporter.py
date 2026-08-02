# -*- coding: utf-8 -*-
"""
Envio dos resultados de inferencia para o servidor (VascoCloud).

No campo o dispositivo pode estar sem rede, por isso nenhuma falha de rede
levanta excepcao: o relatorio fica em fila em pending_uploads/ e e reenviado
no ciclo seguinte, do mais antigo para o mais recente.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent

DEFAULT_TIMEOUT = 10


class ResultsReporter:
    def __init__(self, config, pending_dir=None, timeout=None, log_message=None):
        self.config = config
        self.device_id = config["device_id"]
        self.api_key = config["api_key"]
        self.endpoint = config.get("results_endpoint") or self._default_endpoint()
        self.timeout = timeout or config.get("upload_timeout_seconds", DEFAULT_TIMEOUT)
        self.pending_dir = Path(
            pending_dir
            or config.get("pending_uploads_dir")
            or (PROJECT_ROOT / "pending_uploads")
        )
        self.pending_dir.mkdir(parents=True, exist_ok=True)
        self.log = log_message or logging.info

    def _default_endpoint(self):
        base = self.config["server_url"].rstrip("/")
        return f"{base}/devices/{self.device_id}/results"

    def _headers(self):
        return {
            "X-API-Key": self.api_key,
            "Content-Type": "application/json",
        }

    def build_payload(self, session_result):
        """Separa o resumo das deteccoes e junta a identificacao do dispositivo."""
        summary = {k: v for k, v in session_result.items() if k != "detections"}
        for key in ("run_dir", "summary_path", "detections_path"):
            summary.pop(key, None)

        return {
            "device_id": self.device_id,
            "run_id": session_result.get("run_id"),
            "reported_at": datetime.now(timezone.utc).isoformat(),
            "summary": summary,
            "detections": session_result.get("detections", []),
        }

    def _post(self, payload):
        """Devolve True se o servidor aceitou o relatorio. Nunca levanta."""
        try:
            response = requests.post(
                self.endpoint,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
            )
            if response.status_code >= 400:
                self.log(
                    f"Servidor rejeitou o relatorio {payload.get('run_id')}: "
                    f"HTTP {response.status_code}"
                )
                return False
            self.log(f"Relatorio {payload.get('run_id')} enviado com sucesso")
            return True
        except Exception as exc:
            self.log(f"Falha de rede ao enviar {payload.get('run_id')}: {exc}")
            return False

    def queue(self, payload):
        """Guarda o relatorio para reenvio posterior."""
        run_id = payload.get("run_id") or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.pending_dir / f"{run_id}.json"
        if path.exists():
            path = self.pending_dir / f"{run_id}_{int(datetime.now(timezone.utc).timestamp())}.json"

        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2, ensure_ascii=False)
            self.log(f"Relatorio {run_id} em fila para reenvio: {path}")
        except OSError as exc:
            self.log(f"Nao foi possivel guardar o relatorio {run_id} em fila: {exc}")
            return None
        return path

    def pending_files(self):
        """Ficheiros em fila, do mais antigo para o mais recente."""
        if not self.pending_dir.exists():
            return []
        return sorted(self.pending_dir.glob("*.json"), key=lambda p: (p.stat().st_mtime, p.name))

    def flush_pending(self, limit=None):
        """Reenvia a fila. Para no primeiro erro (provavelmente ainda offline)."""
        sent = 0
        failed = 0
        files = self.pending_files()
        if limit is not None:
            files = files[:limit]

        for path in files:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
            except (OSError, ValueError) as exc:
                self.log(f"Relatorio em fila ilegivel, a descartar {path}: {exc}")
                path.unlink(missing_ok=True)
                continue

            if self._post(payload):
                path.unlink(missing_ok=True)
                sent += 1
            else:
                failed += 1
                self.log("Reenvio interrompido: dispositivo provavelmente offline")
                break

        remaining = len(self.pending_files())
        if sent or failed:
            self.log(f"Fila de envios: enviados={sent} falhados={failed} em espera={remaining}")
        return {"sent": sent, "failed": failed, "pending": remaining}

    def report(self, session_result):
        """Envia o resultado da sessao; em caso de falha coloca-o em fila."""
        payload = self.build_payload(session_result)

        if self._post(payload):
            return {"status": "sent", "run_id": payload.get("run_id")}

        queued_path = self.queue(payload)
        return {
            "status": "queued" if queued_path else "lost",
            "run_id": payload.get("run_id"),
            "path": str(queued_path) if queued_path else None,
        }
