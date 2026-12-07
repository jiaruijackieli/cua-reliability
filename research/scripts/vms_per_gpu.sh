# Sourced by run_closure_shard.sh and run_baseline_shard.sh. Desktops per GPU, fixed per served model (2026-10-26)
# so completion times stay comparable across runs of that model; a smaller model can share one GPU with more.
# Counted across all arms on the GPU. A model with no entry is refused rather than run at a guessed count.
vms_per_gpu() {
  case $1 in
    Qwen3.8-27B) echo 8 ;;
    *) echo "No fixed desktops-per-GPU for $1; add it to research/scripts/vms_per_gpu.sh" >&2; return 1 ;;
  esac
}
