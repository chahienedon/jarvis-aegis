"""AEGIS RL Training Loop — Entry point.

Launches the reinforcement learning training session:
  1. Initializes the WSL2 Gymnasium environment
  2. Connects the BIGPICKLE policy network
  3. Runs N episodes of agent-environment interaction
  4. Triggers reflection after each reflection cycle
  5. Logs all results to memory/rl_training_log.json

Usage:
    python rl_train.py                     # Run 10 episodes
    python rl_train.py --episodes 50       # Run 50 episodes
    python rl_train.py --no-model          # Use random policy (no BIGPICKLE)
    python rl_train.py --render            # Show step-by-step output

The script requires: gymnasium, numpy, aiohttp
Install: pip install gymnasium numpy aiohttp
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path

# Ensure the aegis root is on sys.path
AEGIS_ROOT = Path(__file__).resolve().parent
if str(AEGIS_ROOT) not in sys.path:
    sys.path.insert(0, str(AEGIS_ROOT))

from typing import Optional

from core.rl_env import AegisRLEnv, ACTION_SPACE
from core.rl_policy import BigPickleConfig, BigPicklePolicy
from core.rl_self_mod import ReflectionEngine, create_reflection_engine

logger = logging.getLogger("aegis.rl_train")

# --------------------------------------------------------------------------- #
# Training log persistence
# --------------------------------------------------------------------------- #

TRAINING_LOG = AEGIS_ROOT / "memory" / "rl_training_log.json"


def _load_training_log() -> dict:
    if TRAINING_LOG.exists():
        try:
            return json.loads(TRAINING_LOG.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"episodes": [], "summary": {}}


def _save_training_log(data: dict) -> None:
    TRAINING_LOG.parent.mkdir(parents=True, exist_ok=True)
    TRAINING_LOG.write_text(
        json.dumps(data, indent=2, default=str), encoding="utf-8"
    )


# --------------------------------------------------------------------------- #
# Episode runner
# --------------------------------------------------------------------------- #

async def run_episode(
    env: AegisRLEnv,
    policy: Optional[BigPicklePolicy],
    episode_num: int,
    render: bool = False,
) -> dict:
    """Run a single episode and return metrics."""
    obs, info = env.reset(seed=episode_num)
    total_reward = 0.0
    steps = 0
    action_history: list[dict] = []

    while True:
        # Select action
        if policy is not None:
            try:
                action = policy.select_action(
                    info.get("system_state", ""),
                    ACTION_SPACE,
                    history=action_history[-5:],
                )
            except Exception as exc:
                logger.warning("Policy failed, using random: %s", exc)
                action = env.action_space.sample()
        else:
            action = env.action_space.sample()

        # Step environment
        obs, reward, terminated, truncated, info = env.step(action)
        total_reward += reward
        steps += 1

        action_history.append({
            "step": steps,
            "action_idx": action,
            "action_name": info.get("action_name", "?"),
            "reward": reward,
            "rc": info.get("return_code", 0),
        })

        if render:
            print(
                f"  [{steps:>3}] {info.get('action_name', '?'):<16} "
                f"reward={reward:>+6.1f}  cumulative={total_reward:>+7.1f}"
            )

        if terminated or truncated:
            break

    return {
        "episode": episode_num,
        "total_reward": total_reward,
        "steps": steps,
        "mean_reward": total_reward / max(steps, 1),
        "action_history": action_history,
    }


# --------------------------------------------------------------------------- #
# Main training loop
# --------------------------------------------------------------------------- #

async def train(
    num_episodes: int = 10,
    max_steps_per_episode: int = 100,
    use_model: bool = True,
    render: bool = False,
) -> dict:
    """Main training loop."""
    print("=" * 70)
    print("AEGIS RL Training Session")
    print("=" * 70)

    # Initialize environment
    env = AegisRLEnv(
        wsl_distro="Ubuntu",
        max_steps=max_steps_per_episode,
        render_mode="human" if render else None,
    )
    print(f"Environment: {env.action_space.n} actions, {max_steps_per_episode} max steps")

    # Initialize BIGPICKLE policy
    policy = None
    if use_model:
        config = BigPickleConfig.from_env()
        policy = BigPicklePolicy(config=config, action_space_size=env.action_space.n)
        print(f"Policy: BIGPICKLE model ({config.model}) at {config.base_url}")
    else:
        print("Policy: Random (no BIGPICKLE model)")

    # Initialize reflection engine
    reflection = create_reflection_engine(AEGIS_ROOT, policy=policy)
    print(f"Reflection engine: active (backup dir: {reflection.fallback.backup_root})")

    # Load previous training state
    log_data = _load_training_log()
    start_episode = len(log_data.get("episodes", [])) + 1
    all_rewards = [ep["total_reward"] for ep in log_data.get("episodes", [])]

    print(f"Starting from episode {start_episode}")
    print("=" * 70)
    print()

    # Training loop
    episode_results = []
    for i in range(num_episodes):
        ep_num = start_episode + i
        t0 = time.monotonic()

        print(f"--- Episode {ep_num}/{start_episode + num_episodes - 1} ---")

        result = await run_episode(env, policy, ep_num, render=render)
        elapsed = time.monotonic() - t0

        result["wall_time"] = elapsed
        episode_results.append(result)
        all_rewards.append(result["total_reward"])

        # Record reward in reflection engine
        reflection.record_episode_reward(result["total_reward"])

        print(
            f"  Result: reward={result['total_reward']:>+.1f}, "
            f"steps={result['steps']}, "
            f"time={elapsed:.1f}s"
        )

        # Run reflection if appropriate
        if reflection.should_reflect(ep_num):
            print("  >> Running reflection cycle...")
            try:
                ref_result = await reflection.run_reflection(ep_num)
                print(f"  >> Reflection: {ref_result.reward_trend}, applied={ref_result.applied}")
                if ref_result.modification:
                    print(f"  >> Modification: {ref_result.modification.status}")
                    if ref_result.modification.error:
                        print(f"  >> Error: {ref_result.modification.error[:100]}")
            except Exception as exc:
                print(f"  >> Reflection failed: {exc}")

        print()

    # Summary
    print("=" * 70)
    print("Training Complete — Summary")
    print("=" * 70)

    rewards = [r["total_reward"] for r in episode_results]
    avg_reward = sum(rewards) / len(rewards) if rewards else 0
    best_idx = rewards.index(max(rewards)) if rewards else 0
    worst_idx = rewards.index(min(rewards)) if rewards else 0

    summary = {
        "total_episodes": len(episode_results),
        "avg_reward": avg_reward,
        "best_episode": episode_results[best_idx]["episode"] if episode_results else 0,
        "best_reward": max(rewards) if rewards else 0,
        "worst_episode": episode_results[worst_idx]["episode"] if episode_results else 0,
        "worst_reward": min(rewards) if rewards else 0,
        "total_modifications": len(reflection.get_history()),
        "reward_history": all_rewards,
    }

    print(f"  Episodes: {summary['total_episodes']}")
    print(f"  Avg reward: {summary['avg_reward']:.2f}")
    print(f"  Best: episode {summary['best_episode']} (reward={summary['best_reward']:.1f})")
    print(f"  Worst: episode {summary['worst_episode']} (reward={summary['worst_reward']:.1f})")
    print(f"  Self-modifications applied: {summary['total_modifications']}")

    # Print modification history
    mod_history = reflection.get_history()
    if mod_history:
        print("\n  Modification History:")
        for m in mod_history:
            print(
                f"    [{m.status:>14}] {m.target_file} at ep{m.episode} "
                f"(backup: {Path(m.backup_path).name})"
            )

    # Save training log
    log_data["episodes"].extend(episode_results)
    log_data["summary"] = summary
    _save_training_log(log_data)
    print(f"\n  Log saved to: {TRAINING_LOG}")
    print("=" * 70)

    return summary


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(
        description="AEGIS RL Training Loop",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--episodes", type=int, default=10,
        help="Number of episodes to train (default: 10)",
    )
    parser.add_argument(
        "--max-steps", type=int, default=100,
        help="Max steps per episode (default: 100)",
    )
    parser.add_argument(
        "--no-model", action="store_true",
        help="Use random policy instead of BIGPICKLE model",
    )
    parser.add_argument(
        "--render", action="store_true",
        help="Show step-by-step output",
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args()

    # Setup logging
    level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(
                str(AEGIS_ROOT / "logs" / "rl_training.log"),
                encoding="utf-8",
            ),
        ],
    )

    # Ensure logs dir exists
    (AEGIS_ROOT / "logs").mkdir(parents=True, exist_ok=True)

    try:
        summary = asyncio.run(
            train(
                num_episodes=args.episodes,
                max_steps_per_episode=args.max_steps,
                use_model=not args.no_model,
                render=args.render,
            )
        )
        sys.exit(0 if summary.get("avg_reward", 0) >= 0 else 1)
    except KeyboardInterrupt:
        print("\nTraining interrupted by user.")
        sys.exit(130)
    except Exception as exc:
        logger.error("Training failed: %s", exc, exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
