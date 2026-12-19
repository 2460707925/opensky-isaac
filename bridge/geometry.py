"""纯 numpy 几何工具：像素 <-> 世界坐标，四元数运算。

这些函数不依赖 Isaac Sim / omni，可以在桥接进程启动前或单测里直接使用。
四元数统一采用 (w, x, y, z) 顺序，与 IsaacLab 一致。
"""

from __future__ import annotations

import numpy as np

_EPS = 1e-9


def _normalize(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > _EPS else v


def quat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Hamilton 乘积，a * b。"""
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array(
        [
            aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw,
        ]
    )


def quat_inv(q: np.ndarray) -> np.ndarray:
    w, x, y, z = q
    return np.array([w, -x, -y, -z])


def quat_rotate(q: np.ndarray, v: np.ndarray) -> np.ndarray:
    """把向量 v 用四元数 q 旋转。"""
    w, x, y, z = q
    qv = np.array([x, y, z])
    t = 2.0 * np.cross(qv, v)
    return v + w * t + np.cross(qv, t)


def quat_from_matrix(r: np.ndarray) -> np.ndarray:
    """3x3 旋转矩阵 -> (w, x, y, z)，Shepperd 算法。"""
    m = np.asarray(r, dtype=np.float64)
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]
    tr = m00 + m11 + m22
    if tr > 0.0:
        s = np.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = np.sqrt(1.0 + m00 - m11 - m22) * 2.0
        w = (m21 - m12) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = np.sqrt(1.0 + m11 - m00 - m22) * 2.0
        w = (m02 - m20) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = np.sqrt(1.0 + m22 - m00 - m11) * 2.0
        w = (m10 - m01) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    q = np.array([w, x, y, z])
    return _normalize(q)


def quat_from_lookat(eye, target, up=(0.0, 0.0, 1.0)) -> np.ndarray:
    """构造 OpenGL 相机约定的朝向四元数（相机沿本地 -Z 看，+Y 朝上）。

    返回值可直接放进 CameraCfg.OffsetCfg(convention="opengl")。
    """
    eye = np.asarray(eye, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    up = np.asarray(up, dtype=np.float64)
    forward = _normalize(target - eye)
    right = np.cross(forward, up)
    if np.linalg.norm(right) < _EPS:
        right = np.cross(forward, np.array([0.0, 1.0, 0.0]))
    right = _normalize(right)
    upv = np.cross(right, forward)
    # 相机本地轴在世界中的列向量：X=right, Y=up, Z=-forward
    r = np.column_stack([right, upv, -forward])
    return quat_from_matrix(r)


def pixel_to_camera_ray(u: float, v: float, intrinsic: np.ndarray) -> np.ndarray:
    """像素坐标 -> 相机 ROS 系下的单位方向向量。"""
    fx = float(intrinsic[0, 0])
    fy = float(intrinsic[1, 1])
    cx = float(intrinsic[0, 2])
    cy = float(intrinsic[1, 2])
    ray = np.array([(u - cx) / fx, (v - cy) / fy, 1.0])
    return _normalize(ray)


def pixel_to_world(
    u: float,
    v: float,
    depth: np.ndarray,
    intrinsic: np.ndarray,
    cam_pos_w: np.ndarray,
    cam_quat_w_ros: np.ndarray,
    plane_z: float = 0.02,
    max_depth: float = 8.0,
):
    """像素 -> 世界坐标点。

    depth 为 IsaacLab 的 ``distance_to_image_plane``（沿相机光轴的距离），
    形状 (H, W) 或 (H, W, 1)。
    ROS 相机约定：前向 +Z，上向 -Y；intrinsic 与该约定匹配。

    返回 (point_w, source) 或 (None, None)。背景像素深度无效时，
    退化为与水平面 z=plane_z 的射线求交。
    """
    depth = np.asarray(depth)
    if depth.ndim == 3:
        depth = depth[..., 0]
    h, w = depth.shape
    uu = int(np.clip(round(float(u)), 0, w - 1))
    vv = int(np.clip(round(float(v)), 0, h - 1))

    fx = float(intrinsic[0, 0])
    fy = float(intrinsic[1, 1])
    cx = float(intrinsic[0, 2])
    cy = float(intrinsic[1, 2])

    d = float(depth[vv, uu])
    if np.isfinite(d) and 0.05 < d < max_depth:
        # 深度是沿光轴的距离，所以相机系下点为 (x*d, y*d, d)
        p_cam = np.array([(uu - cx) / fx * d, (vv - cy) / fy * d, d])
        return np.asarray(cam_pos_w) + quat_rotate(cam_quat_w_ros, p_cam), "depth"

    # 背景无效深度：与水平面求交
    ray_cam = pixel_to_camera_ray(uu, vv, intrinsic)
    ray_w = quat_rotate(cam_quat_w_ros, ray_cam)
    if abs(float(ray_w[2])) > 1e-4:
        t = (float(plane_z) - float(cam_pos_w[2])) / float(ray_w[2])
        if 0.1 < t < max_depth:
            return np.asarray(cam_pos_w) + ray_w * t, "plane"
    return None, None


def world_to_frame(p_w, frame_pos_w, frame_quat_w) -> np.ndarray:
    """世界坐标点 -> 指定坐标系（如机器人 root 系）。"""
    inv = quat_inv(np.asarray(frame_quat_w))
    return quat_rotate(inv, np.asarray(p_w) - np.asarray(frame_pos_w))


def frame_pose_from_world(pos_w, quat_w, frame_pos_w, frame_quat_w):
    """世界位姿 -> 指定坐标系下的 (pos, quat)。"""
    inv = quat_inv(np.asarray(frame_quat_w))
    pos = quat_rotate(inv, np.asarray(pos_w) - np.asarray(frame_pos_w))
    quat = quat_mul(inv, np.asarray(quat_w))
    return pos, quat
