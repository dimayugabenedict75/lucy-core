# Skill: hardware-stats
# Description: Real facts about this PC's hardware (CPU, GPU, VRAM, RAM, drives): specs, current use and health.
# Execution:
# - Call the hardware_info tool (part: all, cpu, ram, gpu or disk). It measures on this Windows PC right now.
# - Never answer a hardware question from memory, from the model's training, or by guessing.
# - Never use shell commands for this (lscpu, free, df, nvidia-smi, rocm-smi do not exist on Windows).
# - Whatever the result lists as "Not measured", say it was not measured. No estimates.
# - If hardware_info fails, tell the user you could not measure it.
# Output: A concise summary with the numbers from the tool and the time they were measured.