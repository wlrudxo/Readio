from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _probe_external_runtime() -> None:
    from backend.app.config import resolve_irodori_tts_dir

    irodori_dir = resolve_irodori_tts_dir()
    if str(irodori_dir) not in sys.path:
        sys.path.insert(0, str(irodori_dir))

    import torch
    from irodori_tts.config import ModelConfig

    from irodori_tts.inference_runtime import (
        list_available_runtime_devices,
        list_available_runtime_precisions,
        resolve_runtime_device,
        resolve_runtime_dtype,
    )

    payload: dict[str, object] = {
        "python_executable": sys.executable,
        "irodori_tts_dir": str(irodori_dir),
        "torch_version": torch.__version__,
        "torch_cuda_version": torch.version.cuda,
        "cuda_available": bool(torch.cuda.is_available()),
        "device_count": torch.cuda.device_count() if torch.cuda.is_available() else 0,
        "available_runtime_devices": list_available_runtime_devices(),
        "meanflow_supported": "flow_parameterization" in ModelConfig.__dataclass_fields__,
    }

    if torch.cuda.is_available():
        device = resolve_runtime_device("cuda")
        payload["selected_device"] = str(device)
        payload["device_name"] = torch.cuda.get_device_name(device)
        payload["available_precisions"] = list_available_runtime_precisions(device)

        try:
            dtype = resolve_runtime_dtype(precision="bf16", device=device)
            sample = torch.randn((2, 2), device=device, dtype=dtype)
            payload["bf16_probe"] = {
                "ok": True,
                "dtype": str(dtype),
                "tensor_dtype": str(sample.dtype),
            }
        except Exception as exc:  # pragma: no cover - diagnostic script
            payload["bf16_probe"] = {
                "ok": False,
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
    else:
        payload["selected_device"] = "cpu"
        payload["available_precisions"] = list_available_runtime_precisions("cpu")
        payload["bf16_probe"] = {
            "ok": False,
            "error_type": "CudaUnavailable",
            "error": "torch.cuda.is_available() is False",
        }

    print(json.dumps(payload, ensure_ascii=False, indent=2))


def main() -> None:
    if "--external-runtime-probe" in sys.argv:
        _probe_external_runtime()
        return

    from backend.app.services.tts_runtime_service import build_subprocess_env, resolve_irodori_python

    irodori_python = resolve_irodori_python()
    result = subprocess.run(
        [str(irodori_python), str(Path(__file__).resolve()), "--external-runtime-probe"],
        cwd=str(ROOT_DIR),
        env=build_subprocess_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
