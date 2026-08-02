import json
from pathlib import Path
from datetime import datetime


class ModelManager:
    def __init__(self, models_dir, active_model_file):
        self.models_dir = Path(models_dir)
        self.active_model_file = Path(active_model_file)

    def list_local_models(self):
        models = []
        if not self.models_dir.exists():
            return models

        for item in self.models_dir.iterdir():
            if not item.is_dir() or item.name == "incoming":
                continue

            manifest = item / "manifest.json"
            labels = item / "labels.json"
            config = item / "config.json"

            if manifest.exists() and labels.exists() and config.exists():
                models.append({
                    "model_name": item.name,
                    "manifest_path": str(manifest),
                    "labels_path": str(labels),
                    "config_path": str(config)
                })

        return sorted(models, key=lambda x: x["model_name"])

    def get_active_model(self):
        if not self.active_model_file.exists():
            return None

        with open(self.active_model_file, "r", encoding="utf-8") as f:
            return json.load(f)

    def set_active_model(self, model_name, version):
        payload = {
            "active_model": model_name,
            "version": version,
            "last_update": datetime.utcnow().isoformat()
        }

        with open(self.active_model_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def get_active_paths(self):
        active = self.get_active_model()
        if not active:
            raise FileNotFoundError("active_model.json not found or empty")

        model_dir = self.models_dir / active["active_model"]

        return {
            "model_dir": model_dir,
            "manifest_path": model_dir / "manifest.json",
            "labels_path": model_dir / "labels.json",
            "config_path": model_dir / "config.json"
        }