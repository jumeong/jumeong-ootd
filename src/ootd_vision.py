from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import local
from types import SimpleNamespace
from urllib.request import urlopen

import cv2
import numpy as np
import onnxruntime as ort


POSE_MODEL = (
    "https://huggingface.co/unileon-robotics/YOLO11-ONNX/resolve/a7b7ac1/yolo11n-pose.onnx",
    "84159992482a6011cea95f352180cdef6088808c11872a823e2f2a868a31d0b9",
)
VISION_MODEL = (
    "https://huggingface.co/Xenova/dinov2-small/resolve/560a572/onnx/model.onnx",
    "83141175ec78b4ff9a2bb58a4c7c264ba0054d1c2e122e5a8114b79a8d4179ea",
)
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


@dataclass(frozen=True)
class Match:
    time: float
    score: float
    sharpness: float


def crop(image, left, top, right, bottom):
    height, width = image.shape[:2]
    return image[max(0, round(top)):min(height, round(bottom)),
                 max(0, round(left)):min(width, round(right))]


def product_crop(image):
    height, width = image.shape[:2]
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.float32)
    corners = np.concatenate((lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]))
    background = np.median(corners, axis=0)
    mask = (np.linalg.norm(lab - background, axis=2) > 27).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count > 1:
        left, top, w, h, area = stats[1:][np.argmax(stats[1:, cv2.CC_STAT_AREA])]
        if 0.08 < area / (height * width) < 0.8 and w >= 45 and h >= 45:
            return crop(image, left + w * 0.18, top + h * 0.16, left + w * 0.82, top + h * 0.86)
    return crop(image, width * 0.20, height * 0.15, width * 0.80, height * 0.85)


def upper_bodies(image, detections):
    bodies = []
    for box, landmarks in detections:
        joints = landmarks[:, :2]
        conf = landmarks[:, 2]
        if min(conf[5:7]) < 0.35:
            continue
        shoulder = joints[5:7].mean(axis=0)
        shoulder_width = np.linalg.norm(joints[5] - joints[6])
        if shoulder_width < 28:
            continue
        if min(conf[11:13]) >= 0.35:
            hip = joints[11:13].mean(axis=0)
        else:
            hip = shoulder + [0, shoulder_width * 1.40]
        torso_height = hip[1] - shoulder[1]
        if torso_height < shoulder_width * 0.30:
            continue
        left = max(box[0], min(shoulder[0], hip[0]) - shoulder_width * 0.62)
        right = min(box[2], max(shoulder[0], hip[0]) + shoulder_width * 0.62)
        torso = crop(image, left, shoulder[1], right, shoulder[1] + torso_height * 0.94)
        if min(torso.shape[:2]) >= 36:
            bodies.append(torso)
    return bodies


def lower_bodies(image, detections):
    bodies = []
    for (left, top, right, bottom), landmarks in detections:
        width, height = right - left, bottom - top
        joints = landmarks[:, :2]
        visible = landmarks[:, 2] >= 0.35
        hips = joints[11:13][visible[11:13]]
        knees = joints[13:15][visible[13:15]]
        if not len(hips) and not len(knees):
            continue
        if len(hips):
            center_x, hip_y = hips.mean(axis=0)
        else:
            center_x, knee_y = knees.mean(axis=0)
            hip_y = knee_y - 0.25 * height
        knee_y = knees[:, 1].max() if len(knees) else hip_y + 0.65 * width
        waist = max(top, hip_y - 0.18 * width)
        hem = min(bottom, max(knee_y + 0.20 * width, hip_y + 0.65 * width))
        points = np.concatenate((hips, knees))
        start = max(left, min(center_x - 0.38 * width, points[:, 0].min() - 0.17 * width))
        end = min(right, max(center_x + 0.38 * width, points[:, 0].max() + 0.17 * width))
        pants = crop(image, start, waist, end, hem)
        if min(pants.shape[:2]) >= 36:
            bodies.append(pants)
    return bodies


def palette(image):
    image = cv2.resize(image, (96, 96), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(image[8:88, 14:82], cv2.COLOR_BGR2HSV)
    hue, saturation, value = hsv.reshape(-1, 3).astype(np.float32).T
    # Hue is unreliable in near-neutral fabric. Retain brightness in separate bins.
    chroma = np.clip((saturation - 18) / 55, 0, 1)
    hue_bin = (hue / 15 + 0.5).astype(int) % 12
    brightness_bin = np.minimum(3, (value / 64).astype(int))
    histogram = np.concatenate((
        np.bincount(hue_bin, weights=chroma, minlength=12),
        np.bincount(brightness_bin, weights=1 - chroma, minlength=4),
    ))
    return np.sqrt(histogram / histogram.sum())


def sharpness(image):
    gray = cv2.resize(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (128, 128))
    return min(1.0, math.log1p(cv2.Laplacian(gray, cv2.CV_32F).var()) / 8)


def cached_model(path, source):
    if path.is_file():
        return str(path)
    url, expected = source
    print(f"분석 모델 받는 중 · {path.name}", flush=True)
    digest = sha256()
    temporary = None
    try:
        with urlopen(url, timeout=45) as response, NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != expected:
            raise ValueError(f"분석 모델 체크섬이 일치하지 않습니다: {path.name}")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return str(path)


class IntelGpuSession:
    def __init__(self, path, core, model_cache):
        self.compiled = core.compile_model(path, "GPU", {
            "CACHE_DIR": str(model_cache / "openvino"), "PERFORMANCE_HINT": "LATENCY",
        })
        model_input = self.compiled.input(0)
        self.input = SimpleNamespace(
            name=model_input.get_any_name(),
            shape=[dimension.get_length() if dimension.is_static else "dynamic"
                   for dimension in model_input.get_partial_shape()],
        )
        self.requests = local()

    def get_inputs(self):
        return [self.input]

    def run(self, output_names, inputs):
        if not hasattr(self.requests, "request"):
            self.requests.request = self.compiled.create_infer_request()
        request = self.requests.request
        request.infer(inputs)
        if output_names is None:
            return [request.get_output_tensor(0).data.copy()]
        return [request.get_tensor(name).data.copy() for name in output_names]


class GarmentMatcher:
    def __init__(self, references, cache, confirmed=(), device="cpu", region="upper"):
        self.body_crops = lower_bodies if region == "lower" else upper_bodies
        model_cache = cache / "models"
        model_cache.mkdir(parents=True, exist_ok=True)
        pose_path = cached_model(model_cache / "yolo11n-pose.onnx", POSE_MODEL)
        model_path = cached_model(model_cache / "dinov2-small.onnx", VISION_MODEL)
        if device == "intel-gpu":
            try:
                from openvino import Core
            except ImportError as error:
                raise RuntimeError("Intel GPU 분석에는 openvino 패키지가 필요합니다.") from error
            core = Core()
            if "GPU" not in core.available_devices:
                raise RuntimeError("OpenVINO에서 Intel GPU를 찾지 못했습니다.")
            self.pose = IntelGpuSession(pose_path, core, model_cache)
            self.model = IntelGpuSession(model_path, core, model_cache)
        else:
            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            self.pose = ort.InferenceSession(pose_path, options, providers=["CPUExecutionProvider"])
            self.model = ort.InferenceSession(model_path, options, providers=["CPUExecutionProvider"])
        self.pose_input = self.pose.get_inputs()[0]
        self.model_input = self.model.get_inputs()[0]

        reference_crops = []
        for reference in [*references, *confirmed]:
            image = self.resize_reference(reference)
            bodies = self.body_crops(image, self.detect_pose(image))
            reference_crops.append(max(bodies, key=lambda body: body.size) if bodies else product_crop(image))
        self.reference_embeddings = self.embeddings(reference_crops)
        self.reference_palettes = np.stack([palette(image) for image in reference_crops])
        self.gallery_count = len(references)
        self.has_confirmed = bool(confirmed)

    @staticmethod
    def resize_reference(image):
        scale = min(1, 768 / max(image.shape[:2]))
        return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image

    def detect_pose(self, image):
        _, _, input_height, input_width = self.pose_input.shape
        height, width = image.shape[:2]
        scale = min(input_width / width, input_height / height)
        resized = cv2.resize(image, (round(width * scale), round(height * scale)))
        resized_height, resized_width = resized.shape[:2]
        left = (input_width - resized_width) // 2
        top = (input_height - resized_height) // 2
        input_image = np.full((input_height, input_width, 3), 114, dtype=np.uint8)
        input_image[top:top + resized_height, left:left + resized_width] = resized
        blob = cv2.dnn.blobFromImage(input_image, 1 / 255, swapRB=True)
        rows = self.pose.run(None, {self.pose_input.name: blob})[0][0].T
        rows = rows[rows[:, 4] >= 0.35]
        xywh = rows[:, :4].copy()
        xywh[:, :2] -= xywh[:, 2:] / 2
        indices = cv2.dnn.NMSBoxes(xywh.tolist(), rows[:, 4].tolist(), 0.35, 0.45)
        detections = []
        for index in indices:
            x, y, box_width, box_height = xywh[index]
            box = ((x - left) / scale, (y - top) / scale,
                   (x + box_width - left) / scale, (y + box_height - top) / scale)
            landmarks = rows[index, 5:].reshape(17, 3).copy()
            landmarks[:, :2] = (landmarks[:, :2] - [left, top]) / scale
            detections.append((box, landmarks))
        return detections

    @staticmethod
    def dino_pixels(image):
        height, width = image.shape[:2]
        scale = 256 / min(height, width)
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_CUBIC)
        top, left = (resized.shape[0] - 224) // 2, (resized.shape[1] - 224) // 2
        pixels = resized[top:top + 224, left:left + 224].astype(np.float32) / 255
        return ((pixels - MEAN) / STD).transpose(2, 0, 1)

    def embeddings(self, images):
        batches = []
        batch_size = 8 if isinstance(self.model_input.shape[0], str) else 1
        for offset in range(0, len(images), batch_size):
            pixels = np.stack([self.dino_pixels(image) for image in images[offset:offset + batch_size]])
            features = self.model.run(["last_hidden_state"], {self.model_input.name: pixels})[0]
            pooled = np.concatenate((features[:, 0], features[:, 1:].mean(1)), axis=1)
            batches.append(pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-8))
        return np.concatenate(batches)

    def matches(self, frames):
        frames = iter(frames)
        while batch := list(islice(frames, 8)):
            crops = []
            times = []
            for timestamp, image in batch:
                for garment in self.body_crops(image, self.detect_pose(image)):
                    crops.append(garment)
                    times.append(timestamp)
            if not crops:
                continue
            visuals = self.embeddings(crops) @ self.reference_embeddings.T
            colors = np.stack([palette(image) for image in crops]) @ self.reference_palettes.T
            similarities = 0.84 * visuals + 0.16 * colors
            scores = similarities[:, :self.gallery_count].max(axis=1)
            if self.has_confirmed:
                confirmed_scores = similarities[:, self.gallery_count:].max(axis=1)
                scores = 0.55 * scores + 0.45 * confirmed_scores
            for timestamp, score, garment in zip(times, scores, crops):
                yield Match(timestamp, float(score), sharpness(garment))
