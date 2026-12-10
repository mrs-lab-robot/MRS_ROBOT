#!/usr/bin/env python3
"""Transactional, lossless episode editing for local LeRobot v3 datasets.

Frame tables stay in Arrow (including HF Array2D extensions). Videos contain exactly the retained
episode frames, with decoded RGB pixels checked against the original.
LeRobot supplies its own metadata/statistics writer and reader for validation.
"""

import argparse
import ctypes
import copy
import fcntl
import hashlib
import json
import math
import os
from fractions import Fraction
import subprocess
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import uuid

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from lerobot.datasets.compute_stats import aggregate_stats, get_feature_stats
from lerobot.datasets.lerobot_dataset import LeRobotDataset, LeRobotDatasetMetadata
from lerobot.datasets.utils import get_hf_features_from_features
from lerobot.datasets.video_utils import get_video_info as native_video_info


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def snapshot(root):
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob("*")) if p.is_file()}


def local_name(value):
    require(isinstance(value, str) and value.strip() == value and value not in ("", ".", "..")
            and "/" not in value and "\\" not in value and not value.startswith("."),
            f"数据集/分组名称必须是本地目录名: {value!r}")
    return value


def json_write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


class Source:
    def __init__(self, root, name):
        self.name = local_name(name)
        self.root = (root / name).resolve()
        require(self.root.is_dir(), f"找不到源数据集: {self.root}")
        require(self.root.parent == root, "源数据集不能是指向根目录以外的链接")
        self.before = snapshot(self.root)
        for path in ("meta/info.json", "meta/stats.json", "meta/tasks.parquet"):
            require((self.root / path).is_file(), f"源数据集不完整，缺少 {name}/{path}")
        info = json.loads((self.root / "meta/info.json").read_text())
        require(info.get("total_episodes", 0) > 0 and info.get("total_frames", 0) > 0,
                f"{name}: 空集/历史失败目录不能作为输入，请从原数据按原命令恢复")
        require(list((self.root / "data").glob("*/*.parquet")), f"{name}: 缺少 data 帧文件")
        require(list((self.root / "meta/episodes").glob("*/*.parquet")), f"{name}: 缺少 episode 元数据")
        self.meta = LeRobotDatasetMetadata(name, root=self.root)
        require(self.meta.info["codebase_version"] == "v3.0", "只支持 LeRobot v3.0 格式")
        self.rows = []
        for path in sorted((self.root / "meta/episodes").rglob("*.parquet")):
            self.rows.extend(pq.read_table(path).to_pylist())
        self.rows.sort(key=lambda row: row["episode_index"])
        require(len(self.rows) > 0 and len(self.rows) == self.meta.total_episodes,
                f"{name}: episode 元数据为空或数量不符，不能使用失败产生的目录")
        require([r["episode_index"] for r in self.rows] == list(range(len(self.rows))),
                f"{name}: episode 索引不连续")
        offset = 0
        for row in self.rows:
            require(row["length"] > 0 and row["dataset_from_index"] == offset
                    and row["dataset_to_index"] == offset + row["length"],
                    f"{name}: episode 帧范围不一致")
            offset += row["length"]
        require(offset == self.meta.total_frames, f"{name}: 总帧数不一致")
        self.tasks = {int(r.task_index): str(task) for task, r in self.meta.tasks.iterrows()}
        require(len(self.tasks) == self.meta.info["total_tasks"], f"{name}: 任务表数量不符")
        self.cached_path = None
        self.cached_table = None

    def table(self, index):
        row = self.rows[index]
        path = self.root / self.meta.data_path.format(
            chunk_index=row["data/chunk_index"], file_index=row["data/file_index"])
        if path != self.cached_path:
            self.cached_table = pq.read_table(path)
            self.cached_path = path
        table = self.cached_table.filter(pc.equal(self.cached_table["episode_index"], index))
        expected_schema = get_hf_features_from_features(self.meta.features).arrow_schema
        for field in expected_schema:
            require(field.name in table.column_names and table.schema.field(field.name).type == field.type,
                    f"{self.name}: Arrow dtype 与 info.json 不一致: {field.name}")
        length = row["length"]
        require(len(table) == length, f"{self.name}/{index}: 帧数与元数据不符")
        require(table["frame_index"].to_pylist() == list(range(length)), "frame_index 不连续")
        require(table["index"].to_pylist() == list(range(row["dataset_from_index"], row["dataset_to_index"])),
                "全局 index 与 episode 范围不一致")
        ts = np.asarray(table["timestamp"].to_pylist())
        require(np.allclose(ts, np.arange(length) / self.meta.fps, atol=1e-4, rtol=0),
                "timestamp 与 fps 不一致")
        for key, feature in self.meta.features.items():
            if feature["dtype"] in ("video", "image", "string"):
                continue
            require(key in table.column_names, f"缺少特征: {key}")
            values = np.asarray(table[key].to_pylist(), dtype=feature["dtype"])
            shape = tuple(feature["shape"])
            expected = (length,) if shape == (1,) else (length, *shape)
            require(values.shape == expected and np.isfinite(values).all(),
                    f"{key}: 维度错误或包含 NaN/Inf: {values.shape}, 期望 {expected}")
        task_ids = set(table["task_index"].to_pylist())
        require(task_ids <= self.tasks.keys(), "帧中的 task_index 没有对应任务")
        require(set(row["tasks"]) == {self.tasks[i] for i in task_ids}, "episode 任务与帧任务不一致")
        return table


def indices(value, count):
    require(isinstance(value, list) and len(value) > 0, "episode 列表不能为空")
    require(all(type(i) is int and 0 <= i < count for i in value), f"episode 索引必须在 0..{count - 1}")
    require(len(set(value)) == len(value), "episode 列表有重复索引")
    return value


def split_groups(spec, count, seed):
    require(isinstance(spec, dict) and len(spec) >= 2, "split 至少需要两个分组")
    for name in spec:
        local_name(name)
    if all(isinstance(v, list) for v in spec.values()):
        groups = {name: indices(v, count) for name, v in spec.items()}
    else:
        require(all(type(v) in (int, float) and math.isfinite(v) and 0 < v < 1 for v in spec.values()),
                "split 必须全部使用 episode 列表，或全部使用正比例")
        require(math.isclose(sum(spec.values()), 1.0, abs_tol=1e-8), "分割比例之和必须为 1")
        names = list(spec)
        exact = np.array(list(spec.values())) * count
        sizes = np.floor(exact).astype(int)
        for i in np.argsort(-(exact - sizes), kind="stable")[:count - int(sizes.sum())]:
            sizes[i] += 1
        require(np.all(sizes > 0), "episode 太少，比例分割会产生空集；请明确指定列表")
        order = np.random.default_rng(seed).permutation(count).tolist()
        groups, offset = {}, 0
        for name, size in zip(names, sizes, strict=True):
            groups[name] = sorted(order[offset:offset + int(size)])
            offset += int(size)
    flattened = [i for group in groups.values() for i in group]
    require(len(flattened) == len(set(flattened)), "分组之间包含重复 episode，会造成训练/验证泄漏")
    require(set(flattened) == set(range(count)), "分割必须覆盖所有 episode，避免意外遗漏")
    return groups


def stats_from_row(row):
    result = {}
    for key, value in row.items():
        if key.startswith("stats/"):
            _, feature, stat = key.split("/", 2)
            values = np.asarray(value)
            require(np.isfinite(values).all(), f"源统计信息含 NaN/Inf: {key}")
            result.setdefault(feature, {})[stat] = values
    return result


def replace_int(table, key, values):
    index = table.schema.get_field_index(key)
    return table.set_column(index, table.schema.field(index), pa.array(values, type=table[key].type))


def provenance_records(path):
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    require(records and records[0].get("record_type") == "episode", f"provenance 缺少 episode 头: {path}")
    steps = [record for record in records if record.get("record_type") == "step"]
    summaries = [record for record in records if record.get("record_type") == "summary"]
    require(len(summaries) <= 1, f"provenance 有多个 summary: {path}")
    require([record.get("step_index") for record in steps] == list(range(len(steps))),
            f"provenance 步索引不连续: {path}")
    return records, steps, summaries


def copy_provenance(source, old, output, new, name, new_task, table=None):
    path = source.root / "openflex_episode_provenance" / f"episode_{old:06d}.jsonl"
    dest = output / "openflex_episode_provenance" / f"episode_{new:06d}.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    original = source.table(old)
    if table is None:
        table = original
    labels = [new_task if new_task is not None else source.tasks[i] for i in original["task_index"].to_pylist()]
    tasks = list(dict.fromkeys(labels))
    header, records, source_summary = None, None, {}
    if path.exists():
        records, steps, summaries = provenance_records(path)
        require(len(steps) == len(original), f"源 provenance 步数与帧数不同: {path}")
        header = records[0]
        source_summary = summaries[0] if summaries else {}
        archive = output / "meta/edit_sources" / source.name / "openflex_episode_provenance" / path.name
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, archive)
    recorded = header is not None and header.get("provenance_kind", "recorded") != "derived_dataset"
    if recorded:
        edited_header = dict(header)
        edited_header["edited_from"] = {"repo_id": source.name, "episode_index": old,
                                        "original_header": dict(header)}
        edited_header["provenance_kind"] = "recorded"
    else:
        src_row = source.rows[old]
        data_file = source.meta.data_path.format(chunk_index=src_row["data/chunk_index"], file_index=src_row["data/file_index"])
        identity = f"{source.name}/{old}/{source.before[str(data_file)]}"
        edited_header = {"record_type": "episode", "schema_version": 1,
                         "episode_id": str(uuid.uuid5(uuid.NAMESPACE_URL, identity)),
                         "provenance_kind": "derived_dataset", "input_source": "dataset_edit_derived",
                         "recorded_provenance_available": False,
                         "timestamp_basis": "episode_relative",
                         "unavailable_recorded_fields": ["wall_timestamp_ns", "input_action", "robot_command",
                                                          "robot_reported_action", "command_dispatch_enabled"],
                         "edited_from": {"repo_id": source.name, "episode_index": old,
                                         "data_file": str(data_file), "data_sha256": source.before[str(data_file)],
                                         "original_header": header}}
    edited_header.update(dataset_episode_index=new, dataset_repo_id=name, dataset_tasks=tasks,
                         task_id=tasks[0] if len(tasks) == 1 else None)
    summary = dict(source_summary)
    if not recorded:
        summary.update(quality_status="derived_provenance_missing_recorded_history", review_required=True,
                       training_eligible=False, mimic_eligible=False)
    summary.update(record_type="summary", episode_id=edited_header["episode_id"], dataset_episode_index=new,
                   dataset_repo_id=name, dataset_tasks=tasks, task_id=edited_header["task_id"],
                   dataset_frame_count=len(table), sidecar_step_count=len(table))
    summary["edited_from"] = {"repo_id": source.name, "episode_index": old, "original_summary": source_summary}
    with dest.open("wb") as dst:
        dst.write((json.dumps(edited_header, ensure_ascii=False) + "\n").encode())
        if recorded:
            # Keep captured step/event bytes unchanged; rewrite the dataset-specific summary.
            with path.open("rb") as src:
                src.readline()
                for line in src:
                    if line.strip() and json.loads(line).get("record_type") != "summary":
                        dst.write(line)
        else:
            for index, row in enumerate(table.to_pylist()):
                record = {"record_type": "step", "step_index": index,
                          "dataset_frame_index": int(row["index"]), "task_id": labels[index],
                          "observation_timestamp_s": float(row["timestamp"]), "timestamp_basis": "episode_relative",
                          "source_repo_id": source.name, "source_episode_index": old,
                          "source_dataset_frame_index": int(original["index"][index].as_py()),
                          "dataset_action": row.get("action"), "dataset_state": row.get("observation.state"),
                          "provenance_kind": "derived_dataset", "recorded_provenance_available": False}
                dst.write((json.dumps(record, ensure_ascii=False) + "\n").encode())
        dst.write((json.dumps(summary, ensure_ascii=False) + "\n").encode())
    return {"path": str(dest.relative_to(output)), "kind": edited_header["provenance_kind"],
            "steps": len(table), "sha256": digest(dest)}


def validate_provenance(output, edited, selection, new_task):
    folder = output / "openflex_episode_provenance"
    expected = {folder / f"episode_{i:06d}.jsonl" for i in range(len(selection))}
    require(folder.is_dir() and set(folder.glob("*.jsonl")) == expected, "provenance 文件缺失或有多余 episode")
    for index, (source, old) in enumerate(selection):
        records, steps, summaries = provenance_records(folder / f"episode_{index:06d}.jsonl")
        header = records[0]
        row = edited.rows[index]
        require(header.get("dataset_episode_index") == index and header.get("dataset_repo_id") == edited.name,
                "provenance 头的 dataset/episode 引用不正确")
        require(len(steps) == row["length"] and len(summaries) == 1, "provenance 步数或 summary 不完整")
        summary = summaries[0]
        require(summary.get("dataset_episode_index") == index and summary.get("dataset_repo_id") == edited.name
                and summary.get("dataset_frame_count") == row["length"]
                and summary.get("sidecar_step_count") == row["length"], "provenance summary 引用或计数错误")
        require(header.get("dataset_tasks") == row["tasks"] and summary.get("dataset_tasks") == row["tasks"],
                "provenance 任务标签与帧表不一致")
        if header.get("provenance_kind") == "recorded":
            path = source.root / "openflex_episode_provenance" / f"episode_{old:06d}.jsonl"
            source_records, _, _ = provenance_records(path)
            require([r for r in source_records if r.get("record_type") not in ("episode", "summary")]
                    == [r for r in records if r.get("record_type") not in ("episode", "summary")],
                    "原始采集 step/event 被修改")
            original_summary = next((r for r in source_records if r.get("record_type") == "summary"), {})
            for key in ("training_eligible", "mimic_eligible", "quality_status", "review_required"):
                if key in original_summary:
                    require(summary.get(key) == original_summary[key], "不能自动改变采集质量审核状态")
        else:
            require(header.get("provenance_kind") == "derived_dataset"
                    and header.get("recorded_provenance_available") is False, "派生 provenance 未明确标记")
            table = edited.table(index)
            for i, step in enumerate(steps):
                require(step.get("dataset_frame_index") == table["index"][i].as_py()
                        and step.get("task_id") == edited.tasks[table["task_index"][i].as_py()]
                        and step.get("dataset_action") == table["action"][i].as_py()
                        and step.get("dataset_state") == table["observation.state"][i].as_py(),
                        "派生 provenance 与帧数据不一致")


def build(output, name, selection, new_task, operation):
    source = selection[0][0]
    meta = LeRobotDatasetMetadata.create(
        name, source.meta.fps, copy.deepcopy(source.meta.features), robot_type=source.meta.info.get("robot_type"),
        root=output, use_videos=bool(source.meta.video_keys), chunks_size=source.meta.chunks_size,
        data_files_size_in_mb=source.meta.data_files_size_in_mb,
        video_files_size_in_mb=source.meta.video_files_size_in_mb)
    video_cache, video_manifest, provenance, task_map, mapping, offset = {}, [], [], {}, [], 0
    try:
        for new, (src, old) in enumerate(selection):
            print(f"[编辑] {name} episode {new} <- {src.name}/{old}", flush=True)
            original = src.table(old)
            row = src.rows[old]
            length = len(original)
            labels = [new_task if new_task is not None else src.tasks[i]
                      for i in original["task_index"].to_pylist()]
            for label in labels:
                if label not in task_map:
                    task_map[label] = len(task_map)
            meta.save_episode_tasks(list(task_map))
            task_ids = [task_map[label] for label in labels]
            table = replace_int(original, "index", range(offset, offset + length))
            table = replace_int(table, "episode_index", [new] * length)
            table = replace_int(table, "task_index", task_ids)
            chunk, file = divmod(new, meta.chunks_size)
            dest = output / meta.data_path.format(chunk_index=chunk, file_index=file)
            dest.parent.mkdir(parents=True, exist_ok=True)
            pq.write_table(table, dest, compression="snappy")
            roundtrip = pq.read_table(dest)
            require(table.equals(roundtrip, check_metadata=True), "Arrow 写入后校验不一致")
            episode_meta = {"data/chunk_index": chunk, "data/file_index": file}
            for key in meta.video_keys:
                prefix = f"videos/{key}/"
                origin = src.root / src.meta.video_path.format(
                    video_key=key, chunk_index=row[prefix + "chunk_index"], file_index=row[prefix + "file_index"])
                target = output / meta.video_path.format(video_key=key, chunk_index=chunk, file_index=file)
                target.parent.mkdir(parents=True, exist_ok=True)
                if origin not in video_cache:
                    video_cache[origin] = video_fingerprint(origin, meta.features[key], meta.fps)
                wanted = np.asarray(original["timestamp"].to_pylist()) + row[prefix + "from_timestamp"]
                details = write_episode_video(origin, target, wanted, video_cache[origin],
                                              meta.features[key], meta.fps)
                details["video_info"] = video_info(target)
                if new == 0:
                    meta.info["features"][key]["info"] = details["video_info"]
                episode_meta.update({prefix + "chunk_index": chunk, prefix + "file_index": file,
                                     prefix + "from_timestamp": 0.0,
                                     prefix + "to_timestamp": length / meta.fps})
                video_manifest.append({"path": str(target.relative_to(output)), "source_repo_id": src.name,
                                       "source_path": str(origin.relative_to(src.root)),
                                       "source_from_timestamp": row[prefix + "from_timestamp"],
                                       "episode_index": new, **details})
            stats = stats_from_row(row)
            for key in ("index", "episode_index", "task_index"):
                stats[key] = get_feature_stats(np.asarray(table[key].to_pylist()).reshape(-1, 1), axis=0, keepdims=False)
            require(set(meta.features) <= stats.keys(), "缺少用于训练归一化的特征统计")
            meta.save_episode(new, length, list(dict.fromkeys(labels)), stats, episode_meta)
            provenance.append(copy_provenance(src, old, output, new, name, new_task, table))
            mapping.append({"episode_index": new, "source_repo_id": src.name, "source_episode_index": old,
                            "length": length, "dataset_from_index": offset})
            offset += length
    finally:
        meta._close_writer()
    sources = list(dict.fromkeys(src for src, _ in selection))
    for src in sources:
        for path in sorted((src.root / "meta").glob("openflex_*")):
            if path.is_file():
                archive = output / "meta/edit_sources" / src.name / path.name
                archive.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, archive)
    for filename in ("openflex_effective_schema.yaml", "openflex_camera_config.yaml"):
        original = source.root / "meta" / filename
        if original.exists():
            shutil.copyfile(original, output / "meta" / filename)
    config_hashes = {p.name: digest(p) for p in (output / "meta").glob("openflex_*.yaml")}
    json_write(output / "meta/openflex_capture_manifest.json",
               {"version": 1, "dataset_repo_id": name, "mode": "dataset_edit",
                "config_sha256": config_hashes, "source_repo_ids": [src.name for src in sources]})
    json_write(output / "meta/openflex_edit.json",
               {"version": 3, "operation": operation, "task_override": new_task, "video_copy": "exact_episode_frames",
                "video_files": video_manifest,
                "provenance_files": provenance,
                "sources": {src.name: src.before for src in sources}, "episodes": mapping})
    validation = validate_output(output, name, selection, new_task)
    manifest = json.loads((output / "meta/openflex_edit.json").read_text())
    manifest["validation"] = validation
    json_write(output / "meta/openflex_edit.json", manifest)
    return {"repo_id": name, "episodes": len(selection), "frames": offset, "validated": True}


def video_info(path):
    try:
        return native_video_info(path)
    except ValueError:
        # LeRobot 0.4.3's metadata helper lacks gbrp, but its PyAV reader supports it.
        import av
        with av.open(str(path)) as c:
            s = c.streams.video[0]
            require(s.pix_fmt == "gbrp", "无法识别输出视频像素格式")
            return {"video.height": s.height, "video.width": s.width, "video.codec": s.codec_context.name,
                    "video.pix_fmt": s.pix_fmt, "video.is_depth_map": False,
                    "video.fps": float(s.average_rate), "video.channels": 3, "has_audio": bool(c.streams.audio)}


def video_fingerprint(path, feature, fps):
    """Decode every frame, retaining timestamps and RGB hashes, not image buffers."""
    import av
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        height, width, channels = feature["shape"]
        require(channels == 3 and stream.height == height and stream.width == width,
                f"视频尺寸与特征不一致: {path}")
        require(abs(float(stream.average_rate) - fps) < 1e-3, f"视频 fps 不一致: {path}")
        timestamps, hashes, keyframes = [], [], []
        for frame in container.decode(stream):
            require(frame.pts is not None, f"视频缺少帧时间戳: {path}")
            timestamp = float(frame.pts * frame.time_base)
            require(not timestamps or timestamp > timestamps[-1], f"视频时间戳没有递增: {path}")
            timestamps.append(timestamp)
            hashes.append(hashlib.sha256(frame.to_ndarray(format="rgb24").tobytes()).hexdigest())
            keyframes.append(bool(frame.key_frame))
        require(hashes and (not stream.frames or len(hashes) == stream.frames), f"视频帧数异常: {path}")
        duration = float(stream.duration * stream.time_base) if stream.duration is not None else None
        return {"times": np.asarray(timestamps), "hashes": hashes, "keyframes": keyframes,
                "duration": duration}


def locate_frames(times, wanted):
    right = np.clip(np.searchsorted(times, wanted), 0, len(times) - 1)
    left = np.clip(right - 1, 0, len(times) - 1)
    found = np.where(np.abs(times[left] - wanted) < np.abs(times[right] - wanted), left, right)
    require(np.all(np.abs(times[found] - wanted) <= 1e-4), "视频与数据时间戳无法逐帧对齐")
    require(len(set(found.tolist())) == len(wanted), "视频帧映射有重复")
    return found.tolist()


def verify_clip(path, expected_hashes, feature, fps):
    actual = video_fingerprint(path, feature, fps)
    require(actual["hashes"] == expected_hashes, f"裁剪帧数或逐帧 RGB 内容不一致: {path}")
    require(np.allclose(actual["times"], np.arange(len(expected_hashes)) / fps, atol=1e-4, rtol=0),
            f"裁剪后时间戳未从零正确递增: {path}")
    require(actual["duration"] is not None and abs(actual["duration"] - len(expected_hashes) / fps) <= 1e-4,
            f"裁剪后物理视频时长不正确: {path}")


def encode_lossless_rgb(origin, target, positions, fps):
    """For non-keyframe boundaries, preserve decoded RGB via lossless H.264 RGB."""
    import av
    av.logging.set_level(av.logging.ERROR)
    selected = set(positions)
    with av.open(str(origin)) as src, av.open(str(target), "w") as dst:
        source_stream = src.streams.video[0]
        stream = dst.add_stream("libx264rgb", rate=Fraction(str(fps)))
        stream.width, stream.height = source_stream.width, source_stream.height
        stream.pix_fmt = "rgb24"
        stream.options = {"crf": "0", "preset": "fast"}
        offset = 0
        for index, original in enumerate(src.decode(source_stream)):
            if index not in selected:
                continue
            frame = av.VideoFrame.from_ndarray(original.to_ndarray(format="rgb24"), format="rgb24")
            frame.pts, frame.time_base = offset, Fraction(1, 1) / Fraction(str(fps))
            for packet in stream.encode(frame):
                dst.mux(packet)
            offset += 1
        require(offset == len(positions), "无损编码读取的帧数不符")
        for packet in stream.encode():
            dst.mux(packet)


def write_episode_video(origin, target, wanted, source, feature, fps):
    positions = locate_frames(source["times"], wanted)
    require(positions == list(range(positions[0], positions[0] + len(positions))), "episode 视频帧不连续")
    expected = [source["hashes"][i] for i in positions]
    if positions == list(range(len(source["hashes"]))):
        shutil.copyfile(origin, target)
        try:
            verify_clip(target, expected, feature, fps)
            return {"method": "whole_file_copy", "frames": len(positions), "duration_s": len(positions) / fps,
                    "rgb_sha256": expected, "pixels_equal": True}
        except ValueError:
            target.unlink()
    reason = None
    if source["keyframes"][positions[0]] and shutil.which("ffmpeg"):
        result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{wanted[0]:.9f}",
                                 "-i", str(origin), "-t", f"{len(positions) / fps:.9f}", "-map", "0:v:0",
                                 "-c:v", "copy", "-an", "-y", str(target)], capture_output=True, text=True)
        try:
            require(result.returncode == 0, result.stderr[-1500:])
            verify_clip(target, expected, feature, fps)
            return {"method": "packet_remux", "frames": len(positions), "duration_s": len(positions) / fps,
                    "rgb_sha256": expected, "pixels_equal": True}
        except Exception as error:
            reason = str(error)
            target.unlink(missing_ok=True)
    encode_lossless_rgb(origin, target, positions, fps)
    verify_clip(target, expected, feature, fps)
    return {"method": "lossless_rgb_encode", "frames": len(positions), "duration_s": len(positions) / fps,
            "rgb_sha256": expected, "pixels_equal": True, "remux_fallback_reason": reason}


def sync_tree(root):
    for path in root.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
    for path in [*sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True), root]:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def validate_edit_manifest(output, name, edited, selection, new_task, full_video=False, video_cache=None):
    """Check persisted edit evidence, including archived capture configuration and full RGB on audit."""
    manifest = json.loads((output / "meta/openflex_edit.json").read_text())
    operation = manifest.get("operation")
    require(manifest.get("version") == 3 and operation in
            ("modify-task", "delete-episodes", "split", "merge"), "编辑记录版本/操作无效")
    require(manifest.get("task_override") == new_task and
            ((isinstance(new_task, str) and bool(new_task.strip())) if operation == "modify-task"
             else new_task is None), "编辑记录的任务修改参数无效")
    sources = {src.name: src for src, _ in selection}
    require(set(manifest["sources"]) == set(sources), "编辑记录的源数据集列表不符")
    pairs = [(src.name, old) for src, old in selection]
    require(len(pairs) == len(set(pairs)), "编辑记录重复引用源 episode")
    if operation in ("modify-task", "merge"):
        require(set(pairs) == {(src.name, i) for src in sources.values() for i in range(len(src.rows))},
                "修改任务/合并操作遗漏源 episode")
    elif operation == "delete-episodes":
        require(len(sources) == 1 and len(selection) < len(selection[0][0].rows), "删除操作没有删除 episode")
    else:
        require(len(sources) == 1, "分割结果引用多个源数据集")
    expected_mapping = [{"episode_index": i, "source_repo_id": src.name, "source_episode_index": old,
                         "length": edited.rows[i]["length"],
                         "dataset_from_index": edited.rows[i]["dataset_from_index"]}
                        for i, (src, old) in enumerate(selection)]
    require(manifest["episodes"] == expected_mapping, "编辑记录的 episode 映射不符")
    for src in sources.values():
        require(manifest["sources"][src.name] == src.before, f"源文件与编辑记录 SHA256 不一致: {src.name}")
        for relative, sha in src.before.items():
            path = Path(relative)
            if path.parent == Path("meta") and path.name.startswith("openflex_"):
                archived = output / "meta/edit_sources" / src.name / path.name
                require(archived.is_file() and digest(archived) == sha, f"源配置归档缺失/损坏: {archived}")
        for i, (selected, old) in enumerate(selection):
            relative = f"openflex_episode_provenance/episode_{old:06d}.jsonl"
            if selected is src and relative in src.before:
                archived = output / "meta/edit_sources" / src.name / relative
                require(archived.is_file() and digest(archived) == src.before[relative],
                        f"源 provenance 归档缺失/损坏: {archived}")
    first = selection[0][0]
    for filename in ("openflex_effective_schema.yaml", "openflex_camera_config.yaml"):
        relative = f"meta/{filename}"
        path = output / relative
        require((digest(path) if path.is_file() else None) == first.before.get(relative),
                f"输出配置与源配置不同: {filename}")
    capture = json.loads((output / "meta/openflex_capture_manifest.json").read_text())
    require(capture.get("dataset_repo_id") == name and capture.get("mode") == "dataset_edit"
            and capture.get("source_repo_ids") == list(sources), "capture manifest 引用不符")
    require(capture.get("config_sha256") ==
            {p.name: digest(p) for p in (output / "meta").glob("openflex_*.yaml")}, "配置 SHA256 不符")
    traces = manifest["provenance_files"]
    require(len(traces) == len(selection) and {p["path"] for p in traces} ==
            {f"openflex_episode_provenance/episode_{i:06d}.jsonl" for i in range(len(selection))},
            "编辑记录的 provenance 文件列表不符")
    for trace in traces:
        path = output / trace["path"]
        records, steps, _ = provenance_records(path)
        require(digest(path) == trace["sha256"] and trace["steps"] == len(steps)
                and trace["kind"] == records[0]["provenance_kind"], "provenance SHA256/类型/步数不符")
    videos = {v["path"]: v for v in manifest["video_files"]}
    require(len(videos) == len(manifest["video_files"]) and manifest.get("video_copy") == "exact_episode_frames",
            "编辑记录的视频列表重复/裁剪模式错误")
    referenced = set()
    cache = {} if video_cache is None else video_cache
    for i, (src, old) in enumerate(selection):
        row = edited.rows[i]
        for key in edited.meta.video_keys:
            prefix = f"videos/{key}/"
            relative = edited.meta.video_path.format(video_key=key, chunk_index=row[prefix + "chunk_index"],
                                                    file_index=row[prefix + "file_index"])
            referenced.add(relative)
            require(relative in videos, f"编辑记录遗漏视频: {relative}")
            item = videos[relative]
            source_row = src.rows[old]
            source_path = src.meta.video_path.format(video_key=key, chunk_index=source_row[prefix + "chunk_index"],
                                                    file_index=source_row[prefix + "file_index"])
            require(item["episode_index"] == i and item["source_repo_id"] == src.name
                    and item["source_path"] == source_path
                    and item["source_from_timestamp"] == source_row[prefix + "from_timestamp"]
                    and item["frames"] == row["length"] and item["pixels_equal"] is True
                    and abs(item["duration_s"] - row["length"] / edited.meta.fps) <= 1e-4
                    and len(item["rgb_sha256"]) == row["length"], "编辑记录的视频来源/帧数/时长错误")
            if full_video:
                origin = src.root / source_path
                if origin not in cache:
                    cache[origin] = video_fingerprint(origin, src.meta.features[key], src.meta.fps)
                wanted = np.asarray(src.table(old)["timestamp"].to_pylist()) + source_row[prefix + "from_timestamp"]
                expected = [cache[origin]["hashes"][j] for j in locate_frames(cache[origin]["times"], wanted)]
                require(item["rgb_sha256"] == expected, "视频 RGB 记录与源数据不同")
                verify_clip(output / relative, expected, edited.meta.features[key], edited.meta.fps)
                require(item["video_info"] == video_info(output / relative), "视频编码信息与编辑记录不同")
    require(set(videos) == referenced, "编辑记录包含未引用的视频")


def validate_output(output, name, selection, new_task, require_exact_videos=True):
    print(f"[校验] {name}: Arrow、索引、任务、统计、视频和 LeRobot 读取", flush=True)
    edited = Source(output.parent, output.name)
    dataset = LeRobotDataset(name, root=output, video_backend="pyav",
                            delta_timestamps={"action": [0.0, 1 / edited.meta.fps, 2 / edited.meta.fps]})
    require(dataset.num_episodes == len(selection), "LeRobot episode 数量错误")
    require(len(dataset.hf_dataset) == edited.meta.total_frames, "实际 data 总帧数与 info.json 不符")
    data_paths = {output / edited.meta.data_path.format(chunk_index=row["data/chunk_index"],
                                                      file_index=row["data/file_index"]) for row in edited.rows}
    require(data_paths == set((output / "data").rglob("*.parquet")), "data 存在缺失或未引用的帧文件")
    global_stats = aggregate_stats([stats_from_row(row) for row in edited.rows])
    for feature, stats in global_stats.items():
        for stat, values in stats.items():
            require(np.allclose(values, edited.meta.stats[feature][stat], rtol=1e-6, atol=1e-8),
                    f"全局统计与 episode 统计不一致: {feature}/{stat}")
    for i, (source, old) in enumerate(selection):
        actual = edited.table(i)
        original = source.table(old)
        for key in original.column_names:
            if key not in ("index", "episode_index", "task_index"):
                require(original[key].equals(actual[key]), f"编辑损坏了原始帧数据: {key}")
        expected_tasks = [new_task if new_task is not None else source.tasks[t]
                          for t in original["task_index"].to_pylist()]
        require([edited.tasks[t] for t in actual["task_index"].to_pylist()] == expected_tasks,
                "编辑后的任务标签不正确")
        expected_stats = stats_from_row(source.rows[old])
        for key in ("index", "episode_index", "task_index"):
            expected_stats[key] = get_feature_stats(np.asarray(actual[key].to_pylist()).reshape(-1, 1),
                                                    axis=0, keepdims=False)
        actual_stats = stats_from_row(edited.rows[i])
        require(set(actual_stats) == set(expected_stats), "episode 统计特征列表不符")
        for feature, stats in expected_stats.items():
            require(set(actual_stats[feature]) == set(stats), f"episode 统计字段不符: {feature}")
            for stat, value in stats.items():
                require(np.allclose(actual_stats[feature][stat], value, rtol=1e-6, atol=1e-8),
                        f"episode 统计与源数据/重建索引不一致: {feature}/{stat}")
        for feature in edited.meta.features:
            require(feature in edited.meta.stats, f"缺少全局统计: {feature}")
            require(all(np.isfinite(v).all() for v in edited.meta.stats[feature].values()), "统计包含 NaN/Inf")
        row = edited.rows[i]
        if require_exact_videos:
            import av
            for key in edited.meta.video_keys:
                prefix = f"videos/{key}/"
                require(row[prefix + "from_timestamp"] == 0.0 and
                        abs(row[prefix + "to_timestamp"] - row["length"] / edited.meta.fps) <= 1e-4,
                        f"输出 episode 视频范围没有完整重建: {key}")
                path = output / edited.meta.video_path.format(
                    video_key=key, chunk_index=row[prefix + "chunk_index"], file_index=row[prefix + "file_index"])
                with av.open(str(path)) as container:
                    stream = container.streams.video[0]
                    require(stream.frames == row["length"] and stream.duration is not None and
                            abs(float(stream.duration * stream.time_base) - row["length"] / edited.meta.fps) <= 1e-4,
                            f"物理视频帧数/时长与 episode 不一致: {path}")
        for frame in {0, row["length"] // 2, row["length"] - 1}:
            sample = dataset[row["dataset_from_index"] + frame]
            require(sample["task"] == expected_tasks[frame], "LeRobot 返回的任务标签不正确")
            for key, feature in edited.meta.features.items():
                if feature["dtype"] in ("video", "image"):
                    shape = tuple(feature["shape"])
                    require(tuple(sample[key].shape) == (shape[2], shape[0], shape[1]), f"视频尺寸错误: {key}")
                elif key.startswith("observation.tactile."):
                    require(tuple(sample[key].shape) == tuple(feature["shape"]), f"触觉维度错误: {key}")
                if hasattr(sample[key], "isfinite"):
                    require(bool(sample[key].isfinite().all()), f"读取含 NaN/Inf: {key}")
            require(sample["action"].shape[0] == 3 and "action_is_pad" in sample, "训练时序窗口读取失败")
    if require_exact_videos:
        referenced = {output / edited.meta.video_path.format(
            video_key=key, chunk_index=row[f"videos/{key}/chunk_index"], file_index=row[f"videos/{key}/file_index"])
            for row in edited.rows for key in edited.meta.video_keys}
        require(referenced == set((output / "videos").rglob("*.mp4")), "输出包含未引用视频文件")
        require(len(referenced) == len(edited.rows) * len(edited.meta.video_keys), "episode 视频文件意外共用")
    validate_provenance(output, edited, selection, new_task)
    validate_edit_manifest(output, name, edited, selection, new_task)
    del dataset
    return {"episodes": edited.meta.total_episodes, "frames": edited.meta.total_frames,
            "data_files": len(data_paths), "provenance_files": len(selection),
            "data_tasks_stats_video_provenance_checked": True}


def verify(args):
    """Read-only, repeatable verification of existing outputs, independent of stored success flags."""
    root = Path(args.root).expanduser().resolve(strict=True)
    names = json.loads(args.repo_ids)
    require(isinstance(names, list) and names and len(set(names)) == len(names), "待校验数据集列表为空或重复")
    sources, video_cache, results = {}, {}, []
    with (root / ".openflex-edit.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有数据编辑任务正在运行，请等待完成") from None
        for name in names:
            output = root / local_name(name)
            manifest = json.loads((output / "meta/openflex_edit.json").read_text())
            for src_name in manifest["sources"]:
                if src_name not in sources:
                    sources[src_name] = Source(root, src_name)
            selection = []
            for row in manifest["episodes"]:
                src = sources[row["source_repo_id"]]
                old = row["source_episode_index"]
                indices([old], len(src.rows))
                selection.append((src, old))
            require(selection, "编辑记录没有 episode 映射")
            before = snapshot(output)
            validation = validate_output(output, name, selection, manifest.get("task_override"))
            edited = Source(root, name)
            validate_edit_manifest(output, name, edited, selection, manifest.get("task_override"),
                                   full_video=True, video_cache=video_cache)
            require(snapshot(output) == before, f"校验期间数据发生变化: {name}")
            results.append({"repo_id": name, "operation": manifest["operation"],
                            "task_override": manifest.get("task_override"), **validation,
                            "all_video_frames_rgb_checked": True, "read_only": True})
        for src in sources.values():
            require(snapshot(src.root) == src.before, f"校验期间源数据发生变化: {src.name}")
    print(json.dumps({"status": "success", "outputs": results}, ensure_ascii=False), flush=True)
    return results


def publish(source, target):
    # Linux atomic rename with no replacement, even if an external process races us.
    libc = ctypes.CDLL(None, use_errno=True)
    result = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def feature_contract(features):
    return {key: {k: v for k, v in feature.items() if k != "info"}
            for key, feature in features.items()}


def run(args):
    root = Path(args.root).expanduser().resolve(strict=True)
    require(root.is_dir(), "--root 必须是数据集父目录")
    with (root / ".openflex-edit.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有数据编辑任务正在运行，请等待完成") from None
        names = json.loads(args.repo_ids) if args.command == "merge" else [args.repo_id]
        require(isinstance(names, list) and len(names) > 0 and len(set(names)) == len(names), "输入数据集列表为空或有重复")
        sources = [Source(root, name) for name in names]
        first = sources[0]
        for source in sources[1:]:
            require(feature_contract(source.meta.features) == feature_contract(first.meta.features) and source.meta.fps == first.meta.fps
                    and source.meta.info.get("robot_type") == first.meta.info.get("robot_type"),
                    "合并输入的特征、维度、dtype、fps 或 robot_type 不兼容")
            # Names in the effective schema also determine training/inference state semantics.
            path = "meta/openflex_effective_schema.yaml"
            if path in first.before or path in source.before:
                require(first.before.get(path) == source.before.get(path), "合并输入的有效机器人 schema 不同")
        all_episodes = [(source, i) for source in sources for i in range(len(source.rows))]
        if args.command == "split":
            groups = split_groups(json.loads(args.splits), len(first.rows), args.seed)
            outputs = {local_name(f"{first.name}_{key}"): [(first, i) for i in group]
                       for key, group in groups.items()}
        else:
            if args.command == "delete-episodes":
                deleted = indices(json.loads(args.episode_indices), len(first.rows))
                all_episodes = [(first, i) for i in range(len(first.rows)) if i not in deleted]
                require(all_episodes, "不能删除全部 episode，空数据集不能训练")
            outputs = {local_name(args.new_repo_id): all_episodes}
        for name in outputs:
            require(not os.path.lexists(root / name), f"目标已存在，拒绝覆盖: {root / name}；请换新名称")
        new_task = args.new_task if args.command == "modify-task" else None
        if new_task is not None:
            require(bool(new_task.strip()), "新任务名称不能为空")
        committed, result = [], []
        with tempfile.TemporaryDirectory(prefix=".openflex-edit-", dir=root) as stage:
            try:
                for name, selection in outputs.items():
                    result.append(build(Path(stage) / name, name, selection, new_task, args.command))
                for source in sources:
                    require(snapshot(source.root) == source.before, f"源数据集在编辑期间被更改: {source.name}；中止发布")
                for name in outputs:
                    sync_tree(Path(stage) / name)
                print("[发布] 所有输出校验成功，源文件 SHA256 未改变", flush=True)
                for name in outputs:
                    publish(Path(stage) / name, root / name)
                    committed.append(root / name)
                fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except BaseException:
                for path in committed:
                    shutil.rmtree(path)
                raise
        print(json.dumps({"status": "success", "outputs": result, "source_unchanged": True}, ensure_ascii=False), flush=True)
        return result


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    audit = sub.add_parser("verify", help="只读复核现有编辑结果，包含全部视频帧 RGB 和归档 SHA256")
    audit.add_argument("--root", required=True)
    audit.add_argument("--repo_ids", required=True, help='JSON 本地数据集名称列表')
    for command in ("modify-task", "delete-episodes", "split", "merge"):
        s = sub.add_parser(command)
        s.add_argument("--root", required=True)
        if command == "merge":
            s.add_argument("--repo_ids", "--operation.repo_ids", required=True)
            s.add_argument("--new_repo_id", "--repo_id", required=True)
        else:
            s.add_argument("--repo_id", required=True)
            if command != "split":
                s.add_argument("--new_repo_id", required=True)
        if command == "modify-task":
            s.add_argument("--new_task", required=True)
        elif command == "delete-episodes":
            s.add_argument("--episode_indices", required=True)
        elif command == "split":
            s.add_argument("--splits", "--operation.splits", required=True)
            s.add_argument("--seed", type=int, default=42)
    return p


def main():
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f"收到信号 {signum}")
    signal.signal(signal.SIGTERM, interrupted)
    try:
        args = parser().parse_args()
        (verify if args.command == "verify" else run)(args)
    except (Exception, KeyboardInterrupt) as error:
        print(f"[失败] {type(error).__name__}: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
