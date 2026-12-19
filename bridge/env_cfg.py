"""构建带 RGB-D 相机的 IsaacLab 环境配置。

在 Isaac-Lift-Cube-Franka-IK-Abs-v0 的基础上：
- 只保留 1 个环境；
- 去掉超时/掉落终止，便于交互式持续控制；
- 给场景挂一个 TiledCamera（RGB + distance_to_image_plane），
  作为 opensky 眼中的"屏幕"。

必须由桥接进程在用 AppLauncher 启动 kit 之后再导入本模块。
"""

from __future__ import annotations

import numpy as np


def make_lift_cfg(
    width: int = 640,
    height: int = 480,
    cam_pos=(1.45, 0.0, 1.25),
    cam_target=(0.5, 0.0, 0.05),
    focal_length: float = 24.0,
    horizontal_aperture: float = 20.955,
    object_pose_offset=(0.04, 0.12, 0.0),
    object_pose_range=None,
):
    from isaaclab.sensors import TiledCameraCfg
    from isaaclab.sim import PinholeCameraCfg
    from isaaclab_tasks.manager_based.manipulation.lift.config.franka.ik_abs_env_cfg import (
        FrankaCubeLiftEnvCfg,
    )

    from geometry import quat_from_lookat

    cfg = FrankaCubeLiftEnvCfg()

    # 单环境、长 episode：桥接层按 30Hz 持续调用 env.step 保持仿真前进。
    cfg.scene.num_envs = 1
    cfg.episode_length_s = 1.0e9
    cfg.terminations.time_out = None
    cfg.terminations.object_dropping = None
    cfg.observations.policy.enable_corruption = False

    # 物体默认偏向一侧，不再正对夹爪下方。
    # object_pose_range=(x, y, yaw) 会随机化；否则使用 object_pose_offset=(x, y, yaw)。
    # 两者都是相对默认物体位置的偏移（米 / 弧度）。
    try:
        if object_pose_range is not None:
            x, y, yaw = (float(v) for v in object_pose_range)
            pose_range = {
                "x": (-x, x),
                "y": (-y, y),
                "z": (0.0, 0.0),
                "roll": (0.0, 0.0),
                "pitch": (0.0, 0.0),
                "yaw": (-yaw, yaw),
            }
        elif object_pose_offset is not None:
            x, y, yaw = (float(v) for v in object_pose_offset)
            pose_range = {
                "x": (x, x),
                "y": (y, y),
                "z": (0.0, 0.0),
                "roll": (0.0, 0.0),
                "pitch": (0.0, 0.0),
                "yaw": (yaw, yaw),
            }
        else:
            pose_range = {"x": (0.0, 0.0), "y": (0.0, 0.0), "z": (0.0, 0.0)}
        cfg.events.reset_object_position.params["pose_range"] = pose_range
    except (AttributeError, KeyError, TypeError):
        pass

    rotation = quat_from_lookat(cam_pos, cam_target)
    cfg.scene.camera = TiledCameraCfg(
        prim_path="{ENV_REGEX_NS}/Camera",
        update_period=0.0,
        update_latest_camera_pose=True,
        height=height,
        width=width,
        data_types=["rgb", "distance_to_image_plane"],
        spawn=PinholeCameraCfg(
            focal_length=focal_length,
            focus_distance=400.0,
            horizontal_aperture=horizontal_aperture,
            clipping_range=(0.05, 100.0),
        ),
        offset=TiledCameraCfg.OffsetCfg(
            pos=tuple(float(x) for x in np.asarray(cam_pos)),
            rot=tuple(float(x) for x in rotation),
            convention="opengl",
        ),
    )
    return cfg
