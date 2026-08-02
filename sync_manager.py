import json
import shutil
import zipfile
import logging
from pathlib import Path
from datetime import datetime

import requests

from model_manager import ModelManager


class SyncManager:
    def __init__(self, device_config_path):
        self.device_config_path = Path(device_config_path)
        self.config = self._load_json(self.device_config_path)

        self.models_dir = Path(self.config["model_storage_dir"])
        self.active_model_file = Path(self.config["active_model_file"])
        self.log_path = Path(self.config["log_path"])

        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

        logging.basicConfig(
            filename=str(self.log_path),
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(message)s",
            filemode="a"
        )

        self.manager = ModelManager(self.models_dir, self.active_model_file)

    def _load_json(self, path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _headers(self):
        return {
            "X-API-Key": self.config["api_key"],
            "Content-Type": "application/json"
    }

    def log(self, message):
        print(message)
        logging.info(message)

    def get_remote_assignment(self):
        device_id = self.config["device_id"]
        task = self.config.get("assigned_task", "obdetection")
        url = f"{self.config['server_url'].rstrip('/')}/devices/{device_id}/assigned-model"
        self.log(f"Requesting remote assignment: {url}")
        response = requests.get(
            url,
            headers=self._headers(),
            params={"task": task},
            timeout=20
        )
        response.raise_for_status()
        return response.json()
    
    def download_model_package(self, download_url, output_zip):
        if download_url.startswith("/"):
            base_host = self.config["server_url"].split("/api/")[0]
            download_url = f"{base_host}{download_url}"

        self.log(f"Downloading model package from: {download_url}")
        response = requests.get(download_url, headers=self._headers(), stream=True, timeout=60)
        response.raise_for_status()

        with open(output_zip, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)

        self.log(f"Package saved to: {output_zip}")
   
    def extract_package(self, zip_path, extract_to):
        self.log(f"Extracting package: {zip_path}")
        with zipfile.ZipFile(zip_path, "r") as zip_ref:
            zip_ref.extractall(extract_to)

    def find_model_root(self, extract_dir, expected_model_name):
        direct = extract_dir / expected_model_name
        if direct.exists() and direct.is_dir():
            return direct

        for item in extract_dir.iterdir():
            if item.is_dir():
                if (item / "manifest.json").exists() and (item / "labels.json").exists() and (item / "config.json").exists():
                    return item

        raise FileNotFoundError("Could not determine extracted model root")

    def validate_model_folder(self, model_dir):
        manifest_path = model_dir / "manifest.json"
        labels_path = model_dir / "labels.json"
        config_path = model_dir / "config.json"
        weights_dir = model_dir / "weights"

        required = [manifest_path, labels_path, config_path, weights_dir]
        if not all(path.exists() for path in required):
            return False

        manifest = self._load_json(manifest_path)

        required_manifest_fields = [
            "model_id", "version", "task", "backend", "weights_path",
            "input_size", "class_names", "confidence_default", "iou_default",
            "image_format", "source_type", "camera_resolution", "status"
        ]

        for field in required_manifest_fields:
            if field not in manifest:
                self.log(f"Missing field in manifest: {field}")
                return False

        weights_path = model_dir / manifest["weights_path"]
        if not weights_path.exists():
            self.log(f"Declared weights path does not exist: {weights_path}")
            return False

        return True

    def sync_once(self):
        remote = self.get_remote_assignment()

        required_remote_fields = ["model_name", "version", "download_url"]
        missing = [field for field in required_remote_fields if field not in remote]
        if missing:
            raise ValueError(f"Remote assignment missing fields: {missing}")
    
        remote_model_name = remote["model_name"]
        remote_version = remote["version"]
        download_url = remote["download_url"]

        active = self.manager.get_active_model()
        if active and active["active_model"] == remote_model_name and active["version"] == remote_version:
            self.log("No update needed")
            return {"status": "up-to-date", "model": remote_model_name, "version": remote_version}

        incoming_dir = self.models_dir / "incoming"
        incoming_dir.mkdir(exist_ok=True)

        zip_path = incoming_dir / f"{remote_model_name}_{remote_version}.zip"
        extract_dir = incoming_dir / f"{remote_model_name}_{remote_version}"

        if extract_dir.exists():
            shutil.rmtree(extract_dir)

        self.download_model_package(download_url, zip_path)
        self.extract_package(zip_path, extract_dir)

        model_root = self.find_model_root(extract_dir, remote_model_name)
        if not self.validate_model_folder(model_root):
            raise ValueError("Downloaded model package is invalid")

        final_dir = self.models_dir / remote_model_name
        backup_dir = None

        if final_dir.exists():
            backup_dir = self.models_dir / f"{remote_model_name}_backup_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
            shutil.move(str(final_dir), str(backup_dir))
            self.log(f"Backup created at: {backup_dir}")

        try:
            shutil.move(str(model_root), str(final_dir))
            self.manager.set_active_model(remote_model_name, remote_version)
            self.log(f"Model updated successfully: {remote_model_name} {remote_version}")
        except Exception as e:
            self.log(f"Promotion failed: {e}")
            if backup_dir and backup_dir.exists() and not final_dir.exists():
                shutil.move(str(backup_dir), str(final_dir))
                self.log("Rollback completed")
            raise
        finally:
            if zip_path.exists():
                zip_path.unlink()
            if extract_dir.exists():
                shutil.rmtree(extract_dir)

        return {"status": "updated", "model": remote_model_name, "version": remote_version}
