"""自制姿势参考流水线：文字 → 本地 ComfyUI 生成白模 → Depth Anything V2 Small 深度图 → data/pose-custom-zh.json。

不读取任何第三方图库图片，只用 data/custom/pose-specs.json 中的文字描述生成；
每张图的模型文件、种子、提示词、哈希写入 data/custom/pose-provenance.json，便于许可审查。

用 ComfyUI 自带虚拟环境运行（需要 Pillow；depth 子命令另需 torch + transformers）：

  PY=~/Projects/ComfyUI/.venv/bin/python
  $PY scripts/custom_poses.py generate --ckpt RealVisXL_V5.0_fp16.safetensors --model-license "<许可证名，审查后填写>"
  $PY scripts/custom_poses.py depth
  $PY scripts/custom_poses.py build

generate 只补缺失的图片；加 --force 重新生成，--only C001,C002 只处理指定编号。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import random
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT / "data/custom/pose-specs.json"
PROVENANCE = ROOT / "data/custom/pose-provenance.json"
OUTPUT = ROOT / "data/pose-custom-zh.json"
IMG_DIR, THUMB_DIR = "img/custom/pose", "thumbs/custom/pose"
SIZE, THUMB_SIZE, GEN_SIZE = (900, 1200), (300, 400), (896, 1152)
DEPTH_MODEL = "depth-anything/Depth-Anything-V2-Small-hf"
DEPTH_LICENSE = "Apache-2.0"


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def entries(specs: dict, only: set[str] | None):
    for pose in specs["poses"]:
        if only and pose["number"] not in only:
            continue
        for angle in pose["angles"]:
            key = specs["angles"][angle]["key"]
            yield f"custom_{pose['number']}_{key}", pose, angle


def image_paths(item_id: str) -> dict[str, Path]:
    return {
        "image": ROOT / IMG_DIR / f"{item_id}.png",
        "thumb": ROOT / THUMB_DIR / f"{item_id}.jpg",
        "depth": ROOT / "img/depth/custom/pose" / f"{item_id}.webp",
        "depth_thumb": ROOT / "thumbs/depth/custom/pose" / f"{item_id}.webp",
    }


def fit(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """等比缩放后居中裁切到目标尺寸（与原图库 3:4 一致）。"""
    w, h = size
    scale = max(w / img.width, h / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    left, top = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((left, top, left + w, top + h))


def comfy(base: str, path: str, payload: dict | None = None) -> bytes:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read()


def workflow(ckpt: str, prompt: str, negative: str, seed: int, steps: int, cfg: float) -> dict:
    w, h = GEN_SIZE
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            "seed": seed, "steps": steps, "cfg": cfg, "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "custom_pose"}},
    }


def run_comfy(base: str, graph: dict, timeout: int) -> Image.Image:
    prompt_id = json.loads(comfy(base, "/prompt", {"prompt": graph}))["prompt_id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        history = json.loads(comfy(base, f"/history/{prompt_id}")).get(prompt_id)
        if history:
            status = history.get("status", {})
            if status.get("status_str") == "error":
                raise RuntimeError(f"ComfyUI 执行失败: {status.get('messages')}")
            images = history.get("outputs", {}).get("7", {}).get("images", [])
            if images:
                query = urllib.parse.urlencode({k: images[0][k] for k in ("filename", "subfolder", "type")})
                return Image.open(io.BytesIO(comfy(base, f"/view?{query}"))).convert("RGB")
        time.sleep(2)
    raise TimeoutError(f"等待 ComfyUI 超时: {prompt_id}")


def cmd_generate(args, specs: dict, provenance: dict) -> None:
    info = json.loads(comfy(args.comfy, "/object_info/CheckpointLoaderSimple"))["CheckpointLoaderSimple"]
    if args.ckpt not in info["input"]["required"]["ckpt_name"][0]:
        raise SystemExit(f"ComfyUI 中找不到模型: {args.ckpt}")
    for item_id, pose, angle in entries(specs, args.only):
        paths = image_paths(item_id)
        if paths["image"].exists() and not args.force:
            continue
        style = specs["styles"][pose.get("style", args.style)]
        prompt = style["prompt"].format(pose=pose["pose"], angle=specs["angles"][angle]["prompt"])
        seed = random.randrange(2**32) if args.seed is None else args.seed
        started = time.time()
        img = fit(run_comfy(args.comfy, workflow(args.ckpt, prompt, style["negative"], seed, args.steps, args.cfg), args.timeout), SIZE)
        for key in ("image", "thumb"):
            paths[key].parent.mkdir(parents=True, exist_ok=True)
        img.save(paths["image"], optimize=True)
        img.resize(THUMB_SIZE, Image.LANCZOS).save(paths["thumb"], quality=88)
        for key in ("depth", "depth_thumb"):
            paths[key].unlink(missing_ok=True)  # 原图变了，旧深度图作废
        provenance[item_id] = {
            "generator": "comfyui-local", "checkpoint": args.ckpt, "model_license": args.model_license,
            "style": pose.get("style", args.style), "prompt": prompt, "negative": style["negative"], "seed": seed, "steps": args.steps, "cfg": args.cfg,
            "sampler": "dpmpp_2m/karras", "generated_size": list(GEN_SIZE), "image_inputs": [],
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "image_sha256": sha256(paths["image"]),
        }
        write_json(PROVENANCE, provenance)
        print(f"{item_id}: {time.time() - started:.0f}s seed={seed}", flush=True)


def cmd_depth(args, specs: dict, provenance: dict) -> None:
    import torch
    from transformers import pipeline

    device = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
    estimator = pipeline("depth-estimation", model=DEPTH_MODEL, device=device)
    for item_id, _, _ in entries(specs, args.only):
        paths = image_paths(item_id)
        if not paths["image"].exists() or (paths["depth"].exists() and not args.force):
            continue
        depth = estimator(Image.open(paths["image"]).convert("RGB"))["depth"].convert("RGB").resize(SIZE, Image.LANCZOS)
        for key in ("depth", "depth_thumb"):
            paths[key].parent.mkdir(parents=True, exist_ok=True)
        depth.save(paths["depth"], quality=90)
        depth.resize(THUMB_SIZE, Image.LANCZOS).save(paths["depth_thumb"], quality=85)
        provenance[item_id].update(depth_model=DEPTH_MODEL, depth_model_license=DEPTH_LICENSE, depth_sha256=sha256(paths["depth"]))
        write_json(PROVENANCE, provenance)
        print(f"{item_id}: depth ok", flush=True)


def cmd_build(args, specs: dict, provenance: dict) -> None:
    rows, missing = [], []
    for item_id, pose, angle in entries(specs, None):
        paths, record = image_paths(item_id), provenance.get(item_id)
        if not record or not paths["image"].exists() or not paths["depth"].exists():
            missing.append(item_id)
            continue
        if sha256(paths["image"]) != record["image_sha256"]:
            raise SystemExit(f"{item_id} 图片与 provenance 哈希不一致，请重新生成")
        system = specs["体系"]
        rows.append({
            "id": item_id, "source": "custom", "体系": system, "姿势编号": pose["number"], "分类": pose["分类"],
            "姿势名称": pose["姿势名称"], "角度": angle,
            "缩略图": f"{THUMB_DIR}/{item_id}.jpg", "原图": f"{IMG_DIR}/{item_id}.png",
            "许可": record["model_license"], "模型": record["checkpoint"],
            "检索": f"{item_id} {system}{pose['分类']}{pose['姿势名称']}{angle} {pose['pose']}",
        })
    write_json(OUTPUT, rows)
    print(f"pose-custom-zh.json: {len(rows)} 条" + (f"；缺图/缺深度 {len(missing)}: {', '.join(missing)}" if missing else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["generate", "depth", "build"])
    parser.add_argument("--only", type=lambda s: {x.strip() for x in s.split(",") if x.strip()})
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--comfy", default="http://127.0.0.1:8188")
    parser.add_argument("--ckpt", default="RealVisXL_V5.0_fp16.safetensors")
    parser.add_argument("--model-license", default="UNVERIFIED", help="生成模型的许可证；审查前保持 UNVERIFIED")
    parser.add_argument("--style", default="human", help="pose-specs.json 中 styles 的键；单个姿势可用 style 字段覆盖")
    parser.add_argument("--seed", type=int)
    parser.add_argument("--steps", type=int, default=28)
    parser.add_argument("--cfg", type=float, default=5.5)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    specs, provenance = load_json(SPECS, None), load_json(PROVENANCE, {})
    {"generate": cmd_generate, "depth": cmd_depth, "build": cmd_build}[args.command](args, specs, provenance)


if __name__ == "__main__":
    main()
