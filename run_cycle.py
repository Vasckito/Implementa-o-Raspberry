# -*- coding: utf-8 -*-
"""
Ponto de entrada de producao: um ciclo completo por cada arranque/despertar.

Sequencia:
  1. sincronizar o modelo atribuido pelo servidor (SyncManager);
  2. reenviar relatorios que ficaram em fila (dispositivo esteve offline);
  3. obter o modelo activo (ModelManager);
  4. correr a sessao de inferencia (inference_session);
  5. guardar/enviar os resultados (results_reporter);
  6. armar o proximo despertar e desligar (power_manager).

Qualquer falha nos passos 1-5 e registada e engolida: o passo 6 corre sempre,
caso contrario o dispositivo ficaria ligado a gastar bateria ou nunca mais
acordava.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import inference_session
from model_manager import ModelManager
from power_manager import PowerManager
from results_reporter import ResultsReporter

PROJECT_ROOT = Path(__file__).resolve().parent
DEVICE_CONFIG_PATH = PROJECT_ROOT / "device_config.json"


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def setup_logging(config):
    log_path = Path(config.get("cycle_log_path") or (PROJECT_ROOT / "logs" / "cycle.log"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(log_path),
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        filemode="a",
    )
    return log_path


def log_message(message):
    print(message)
    logging.info(message)


def sync_models(config_path):
    """Passo 1: verificar/instalar o modelo atribuido. Nunca interrompe o ciclo."""
    try:
        from sync_manager import SyncManager

        result = SyncManager(config_path).sync_once()
        log_message(f"Sincronizacao: {result}")
        return result
    except Exception as exc:
        log_message(f"Sincronizacao falhou (segue com o modelo local): {exc}")
        return {"status": "error", "error": str(exc)}


def run_cycle(config_path=DEVICE_CONFIG_PATH, camera_factory=None, model_factory=None):
    config_path = Path(config_path)
    config = load_json(config_path)
    setup_logging(config)

    log_message("=== Inicio do ciclo ===")
    outcome = {"sync": None, "flush": None, "session": None, "report": None, "power": None}

    reporter = None
    try:
        reporter = ResultsReporter(config, log_message=log_message)
    except Exception as exc:
        log_message(f"Nao foi possivel preparar o envio de resultados: {exc}")

    try:
        outcome["sync"] = sync_models(config_path)

        if reporter is not None:
            outcome["flush"] = reporter.flush_pending()

        manager = ModelManager(
            models_dir=config["model_storage_dir"],
            active_model_file=config["active_model_file"],
        )
        active = manager.get_active_paths()
        model_root = Path(active["model_dir"])
        manifest = load_json(active["manifest_path"])
        labels = load_json(active["labels_path"])
        model_config = load_json(active["config_path"])

        session_cfg = config.get("session", {})
        session_result = inference_session.run_session(
            model_root=model_root,
            manifest=manifest,
            labels=labels,
            config=model_config,
            duration_seconds=session_cfg.get("duration_seconds"),
            max_frames=session_cfg.get("max_frames"),
            camera_factory=camera_factory,
            model_factory=model_factory,
            runs_dir=config.get("runs_dir"),
            log_message=log_message,
        )
        outcome["session"] = {
            "run_id": session_result["run_id"],
            "frames": session_result["frames"],
            "detections_total": session_result["detections_total"],
            "fps": session_result["fps"],
        }

        if reporter is not None:
            outcome["report"] = reporter.report(session_result)

    except Exception as exc:
        logging.exception("Ciclo falhou antes da gestao de energia")
        log_message(f"Erro no ciclo: {exc}")
        outcome["error"] = str(exc)

    finally:
        power = PowerManager(config.get("power"), log_message=log_message)
        try:
            outcome["power"] = power.apply()
        except Exception as exc:
            logging.exception("Gestao de energia falhou")
            log_message(f"Erro na gestao de energia: {exc}")
            outcome["power"] = {"error": str(exc)}
        log_message(f"=== Fim do ciclo === {outcome}")

    return outcome


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ciclo autonomo de inferencia")
    parser.add_argument(
        "--config",
        default=str(DEVICE_CONFIG_PATH),
        help="Caminho para o device_config.json",
    )
    parser.add_argument(
        "--loop",
        action="store_true",
        help="Repetir o ciclo em vez de terminar (apenas util com power.mode='disabled')",
    )
    args = parser.parse_args(argv)

    while True:
        outcome = run_cycle(args.config)
        if not args.loop:
            return 0 if "error" not in outcome else 1

        config = load_json(Path(args.config))
        PowerManager(config.get("power"), log_message=log_message).sleep_until_next_cycle()


if __name__ == "__main__":
    sys.exit(main())
