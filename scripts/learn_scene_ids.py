#!/usr/bin/env python3
"""重新学习当前账号的米家场景 id（sc_id / sa_id）。

## 为什么要学

米家场景里每个触发条件和动作都带一个云端分配的整数 id（sc_id / sa_id）。
云端不校验它们，但米家 App 靠它们匹配 —— 给错了 App 里单选框全空。

没有公开接口能查，唯一来源是**这个账号里已有的真实场景**。
本脚本就是把已有的场景扫一遍，把 id 学进本地缓存。

## 什么时候跑

- 新接入了设备，想在米家模式下编排它
- 在米家 App 里手动建了新自动化
- 页面提示「米家账号里还没有 xxx 的 id」

## 用法

    python scripts/learn_scene_ids.py            # 学并写缓存
    python scripts/learn_scene_ids.py --dry-run  # 只看会学到什么
    python scripts/learn_scene_ids.py --stats    # 看当前缓存状态

注意：这是**每个用户在自己账号里跑**的，仓库里不预置任何 id 表。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description="学习米家场景 id")
    ap.add_argument("--dry-run", action="store_true", help="只看结果，不写缓存")
    ap.add_argument("--stats", action="store_true", help="只看当前缓存统计")
    args = ap.parse_args()

    from app import config, mihome_scene_ids, store, xiaomi_cloud

    profile = store.get_home_profile() or {}
    home_id = str(profile.get("home_id") or "")
    if not home_id:
        print("❌ 没有 home_id，先在设置里登录米家")
        return 1

    if args.stats:
        st = mihome_scene_ids.stats()
        print(f"当前缓存（home_id={home_id}）：")
        print(f"  触发 {st['trigger_models']} 个型号 / {st['trigger_entries']} 条条件")
        print(f"  动作 {st['action_models']} 个型号 / {st['action_entries']} 条动作")
        if not st["trigger_entries"] and not st["action_entries"]:
            print("\n还是空的。跑一次 python scripts/learn_scene_ids.py 学习。")
        return 0

    cfg = config.load()
    prefix = str(cfg.get("cloud_scene_prefix") or "自动托管")

    print(f"拉取账号 {home_id} 的场景……")
    try:
        scenes = xiaomi_cloud.scene_list(home_id)
    except Exception as exc:  # noqa: BLE001
        print(f"❌ 拉场景失败：{exc}")
        return 1

    table = mihome_scene_ids.learn_from_scenes(scenes, managed_prefix=prefix)
    nt = len(table["triggers"])
    na = len(table["actions"])
    et = sum(len(v) for v in table["triggers"].values())
    ea = sum(len(v) for v in table["actions"].values())

    print(f"\n共 {len(scenes)} 条场景（已排除本工具自己建的）：")
    print(f"  触发 {nt} 个型号 / {et} 条条件")
    print(f"  动作 {na} 个型号 / {ea} 条动作")

    if args.dry_run:
        print("\n（--dry-run，没写缓存）")
        return 0

    mihome_scene_ids.save(home_id, table)
    print("\n✅ 已写入本地缓存。米家模式下这些条件/动作现在可以正确编排了。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
