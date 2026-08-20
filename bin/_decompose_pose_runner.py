#!/usr/bin/env python3
"""_decompose_pose_runner.py — yolov8-pose producer for bin/decompose (S018).

Invoked by bin/decompose via the /tmp/yolopose-venv interpreter so the heavy
torch + ultralytics stack stays out of the parent decompose process. Reads a
single source image, runs YOLOv8-pose, writes a skeleton-overlay PNG AND a
sidecar JSON with COCO 17-keypoint structure. Prints a one-line JSON result
on stdout.

Stdout protocol (single line, no extra prints):
  {"status":"ok","out_path":...,"json_path":...,"gpu_sec":...,
   "num_persons":N,"device":...,"cuda":bool}
or {"status":"no_subject","gpu_sec":...,"device":...,"cuda":bool}
or {"status":"failed","error":"..."}.

COCO 17 keypoints (in order): nose, left_eye, right_eye, left_ear, right_ear,
left_shoulder, right_shoulder, left_elbow, right_elbow, left_wrist,
right_wrist, left_hip, right_hip, left_knee, right_knee, left_ankle,
right_ankle.

Skeleton bones: pairs of indices into the 17-keypoint array that define edges.
"""
from __future__ import annotations
import json
import os
import sys
import time
import traceback

WEIGHTS = "/home/tom/models/ultralytics-yolov8-pose/yolov8n-pose.pt"

COCO_NAMES = [
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle",
]

# COCO skeleton bone connectivity (0-indexed)
COCO_BONES = [
    (5, 7), (7, 9),        # left arm
    (6, 8), (8, 10),       # right arm
    (5, 6),                # shoulders
    (5, 11), (6, 12),      # torso sides
    (11, 12),              # hips
    (11, 13), (13, 15),    # left leg
    (12, 14), (14, 16),    # right leg
    (0, 1), (0, 2),        # nose -> eyes
    (1, 3), (2, 4),        # eyes -> ears
]


def main() -> int:
    if len(sys.argv) != 4:
        print(json.dumps({"status": "failed",
                          "error": "usage: _decompose_pose_runner.py <src_image> <out_png> <out_json>"}))
        return 2
    src, out_png, out_json = sys.argv[1], sys.argv[2], sys.argv[3]
    try:
        import numpy as np
        from PIL import Image, ImageDraw
        import torch
        from ultralytics import YOLO

        cuda = torch.cuda.is_available()
        # Reserve cuda:0 for diffusion (per GPU governor convention); prefer cuda:1.
        device = "cuda:1" if cuda and torch.cuda.device_count() > 1 else (
            "cuda:0" if cuda else "cpu")

        t0 = time.time()
        model = YOLO(WEIGHTS)
        # ultralytics auto-moves to device on predict; pass explicitly.
        results = model.predict(src, device=device, verbose=False,
                                conf=0.25, imgsz=640)
        gpu_sec = round(time.time() - t0, 3)

        # results is a list with one Results object (we only fed one image).
        if not results:
            print(json.dumps({"status": "no_subject",
                              "gpu_sec": gpu_sec,
                              "device": str(device), "cuda": cuda,
                              "reason": "no Results returned"}))
            return 0
        res = results[0]
        kp_obj = getattr(res, "keypoints", None)
        boxes = getattr(res, "boxes", None)
        num_persons = 0
        persons = []
        if kp_obj is not None and kp_obj.data is not None:
            # kp_obj.data shape: (N, 17, 3)  → (x, y, score) in pixels
            data = kp_obj.data.detach().cpu().numpy()
            xy = data[..., :2]
            sc = data[..., 2] if data.shape[-1] >= 3 else np.ones(data.shape[:-1])
            box_xyxy = None
            box_conf = None
            if boxes is not None and boxes.xyxy is not None:
                box_xyxy = boxes.xyxy.detach().cpu().numpy()
                if boxes.conf is not None:
                    box_conf = boxes.conf.detach().cpu().numpy()
            num_persons = int(xy.shape[0])
            for i in range(num_persons):
                kp_list = []
                for j in range(min(17, xy.shape[1])):
                    kp_list.append({
                        "name": COCO_NAMES[j] if j < len(COCO_NAMES) else f"k{j}",
                        "x": float(xy[i, j, 0]),
                        "y": float(xy[i, j, 1]),
                        "score": float(sc[i, j]),
                    })
                p = {"keypoints": kp_list}
                if box_xyxy is not None and i < len(box_xyxy):
                    bb = box_xyxy[i].tolist()
                    p["bbox_xyxy"] = [float(v) for v in bb]
                if box_conf is not None and i < len(box_conf):
                    p["bbox_score"] = float(box_conf[i])
                persons.append(p)

        if num_persons == 0:
            # No-subject: still record the run, but don't emit overlay/json files.
            print(json.dumps({"status": "no_subject",
                              "gpu_sec": gpu_sec,
                              "device": str(device), "cuda": cuda,
                              "reason": "no humans detected"}))
            return 0

        # Render skeleton overlay on top of source image.
        src_img = Image.open(src).convert("RGBA")
        overlay = Image.new("RGBA", src_img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        BONE_COLOR = (0, 255, 200, 220)
        KP_COLOR = (255, 64, 64, 240)
        for p in persons:
            kps = p["keypoints"]
            # Draw bones (only if both endpoints have score > 0.3)
            for a, b in COCO_BONES:
                if a >= len(kps) or b >= len(kps):
                    continue
                ka, kb = kps[a], kps[b]
                if ka["score"] > 0.3 and kb["score"] > 0.3:
                    draw.line([(ka["x"], ka["y"]), (kb["x"], kb["y"])],
                              fill=BONE_COLOR, width=4)
            # Draw keypoint dots
            for k in kps:
                if k["score"] > 0.3:
                    r = 5
                    draw.ellipse([k["x"] - r, k["y"] - r, k["x"] + r, k["y"] + r],
                                 fill=KP_COLOR)
        composed = Image.alpha_composite(src_img, overlay).convert("RGB")
        composed.save(out_png, "PNG", optimize=True)

        # Sidecar JSON with structured keypoints.
        sidecar = {
            "_schema": "pose_v0",
            "producer": "yolov8-pose",
            "weights": os.path.basename(WEIGHTS),
            "format": "coco17",
            "names": COCO_NAMES,
            "skeleton": COCO_BONES,
            "image_size": [src_img.size[0], src_img.size[1]],
            "device": str(device),
            "cuda": cuda,
            "gpu_sec": gpu_sec,
            "num_persons": num_persons,
            "persons": persons,
        }
        with open(out_json, "w") as f:
            json.dump(sidecar, f, indent=2)

        print(json.dumps({"status": "ok", "out_path": out_png,
                          "json_path": out_json,
                          "gpu_sec": gpu_sec,
                          "num_persons": num_persons,
                          "device": str(device), "cuda": cuda,
                          "size": os.path.getsize(out_png)}))
        return 0
    except Exception as e:
        print(json.dumps({"status": "failed",
                          "error": f"{type(e).__name__}: {e}",
                          "tb": traceback.format_exc()[-800:]}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
