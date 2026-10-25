#!/usr/bin/env python3
"""浏览/导出 OpenFlex HDF5 采集数据。

用法:
  python3 hdf5_browse.py <file.hdf5>                 # 查看结构 + 每项前几行
  python3 hdf5_browse.py <file.hdf5> --summary       # 只看结构 + 统计
  python3 hdf5_browse.py <file.hdf5> --csv joint_position   # 导出某数据为 CSV
  python3 hdf5_browse.py <file.hdf5> --plot joint_position  # 画关节曲线 (需 matplotlib)

数据字段说明:
  action             (N,22)  送入仿真的 22 维动作 [底盘3, 左臂7, 右臂7, 升降1, 头2, 夹爪2]
  applied_target     (N,22)  应用后的目标
  joint_position     (N,19)  机器人 19 个关节角度 (rad)
  joint_velocity     (N,19)  关节速度
  next_joint_position(N,19)  下一步关节角度
  operator_command   (N,22)  操作者原始命令
  raw_command_json   (N,)    每条 JSON: 手柄位姿/IK结果/按钮/deadman (真实VR才有)
  command_seq        (N,)    命令序号
  sim_time_ns        (N,)    仿真时间 (ns)
  step_index         (N,)    步索引
  lio_pose/velocity  (N,3)   底盘位姿/速度 (x,y,theta) / (vx,vy,wz)
  mimic_annotation/  组      模仿标注: eef_pose(末端4x4), object_pose, subtask 等
"""
import argparse
import csv
import sys

import h5py
import numpy as np


def describe(path: str) -> h5py.File:
    h = h5py.File(path, "r")

    def show(name, obj, depth=0):
        indent = "  " * depth
        if isinstance(obj, h5py.Dataset):
            print(f"{indent}{name}  shape={obj.shape}  dtype={obj.dtype}")
        else:
            print(f"{indent}{name}/")
            for k, v in obj.items():
                show(k, v, depth + 1)

    print(f"文件: {path}")
    h.visititems(show)
    return h


def main():
    ap = argparse.ArgumentParser(description="OpenFlex HDF5 浏览/导出")
    ap.add_argument("hdf5")
    ap.add_argument("--summary", action="store_true", help="只打印结构")
    ap.add_argument("--csv", metavar="DATASET", help="导出指定数据集为 CSV")
    ap.add_argument("--plot", metavar="DATASET", help="画曲线(需matplotlib)")
    args = ap.parse_args()

    h = describe(args.hdf5)
    if args.summary:
        return

    if args.csv:
        d = h[args.csv][:]
        name = args.csv.replace("/", "_")
        with open(f"{name}.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([f"{i}" for i in range(d.shape[1])] if d.ndim > 1 else ["value"])
            w.writerows(d if d.ndim > 1 else [[x] for x in d])
        print(f"已导出 {name}.csv ({d.shape})")
        return

    if args.plot:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        d = h[args.plot][:]
        plt.figure(figsize=(12, 6))
        if d.ndim == 2:
            for i in range(d.shape[1]):
                plt.plot(d[:, i], label=f"dim{i}")
        else:
            plt.plot(d)
        plt.xlabel("step")
        plt.ylabel(args.plot)
        plt.legend(loc="upper right", fontsize=7)
        plt.title(args.plot)
        plt.savefig(f"{args.plot.replace('/', '_')}.png", dpi=150)
        print(f"已保存 {args.plot.replace('/', '_')}.png")
        return

    # 默认: 每个数据集前 3 行
    for k in h.keys():
        obj = h[k]
        if not isinstance(obj, h5py.Dataset) or obj.shape[0] == 0:
            continue
        n = min(3, obj.shape[0])
        print(f"\n--- {k} (前 {n} 行) ---")
        for i in range(n):
            v = obj[i]
            if isinstance(v, bytes):
                print(f"  [{i}] {v.decode('utf-8', 'replace')[:200]}")
            else:
                print(f"  [{i}] {np.asarray(v)}")


if __name__ == "__main__":
    main()
