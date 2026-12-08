# Windows Intel Graphics Dedicated Campaign Audit Report

- **Hardware:** `MSI Z97 XPOWER AC (MS-7914) | Intel(R) Core(TM) i7-4790K CPU @ 4.00GHz (4C/8T) | 15.88 GiB Shared RAM | Intel(R) HD Graphics 4600 (driver 20.19.15.4531, iGPU UMA, no dGPU)`
- **OS:** `Microsoft Windows 10 Pro 22H2 (Build 19045.6466, kernel 10.0.19041.6456, 64 bits)`
- **Execution Backend / Offload:** `llama.cpp_cpu_avx2_intel_igpu_host` (`-ngl 0`)
- **Explicit-NA & Zero-NVML Compliance:** Verified (`nvidia-smi` / NVML never invoked; unavailable user-mode counters explicitly recorded as `N/A`).

## Regime B (Warm KV-Cache) Summary

| Workload | Arm | n | $T_{\text{task}}$ Med (ms) | $T_{\text{orch}}$ Med (ms) | Peak Phys (MB) | Cache Hit % | W5 Score |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| W1 | `bun_minimal` | 30 | 6805.743 | 13.922 | 22.93 | 100.0% | N/A |
| W2 | `bun_minimal` | 30 | 4832.756 | 19.391 | 24.092 | 100.0% | N/A |
| W3 | `bun_minimal` | 30 | 5160.192 | 46.851 | 57.682 | 100.0% | N/A |
| W4 | `bun_minimal` | 30 | 95443.462 | 123.61 | 27.852 | 0.0% | N/A |
| W1 | `neural_baseline` | 30 | 6367.694 | 0.0 | 0.0 | 100.0% | N/A |
| W2 | `neural_baseline` | 30 | 4515.917 | 0.0 | 0.0 | 100.0% | N/A |
| W3 | `neural_baseline` | 30 | 5267.979 | 0.0 | 0.0 | 100.0% | N/A |
| W4 | `neural_baseline` | 30 | 89871.333 | 0.0 | 0.0 | 0.0% | N/A |
| W5 | `neural_baseline` | 30 | 5424.647 | 0.0 | 0.0 | 100.0% | N/A |
| W1 | `openclaw_full` | 30 | 16522.368 | 59.383 | 50.865 | 100.0% | N/A |
| W2 | `openclaw_full` | 30 | 11508.711 | 64.476 | 53.334 | 100.0% | N/A |
| W3 | `openclaw_full` | 30 | 11399.02 | 101.245 | 66.68 | 100.0% | N/A |
| W4 | `openclaw_full` | 30 | 242572.291 | 361.82 | 53.316 | 0.0% | N/A |
| W1 | `openclaw_minimal` | 30 | 6878.41 | 48.845 | 50.812 | 100.0% | N/A |
| W2 | `openclaw_minimal` | 30 | 4910.537 | 53.802 | 53.293 | 100.0% | N/A |
| W3 | `openclaw_minimal` | 30 | 5753.407 | 91.281 | 66.637 | 100.0% | N/A |
| W4 | `openclaw_minimal` | 30 | 95404.219 | 219.32 | 53.348 | 0.0% | N/A |
| W5 | `openclaw_minimal` | 30 | 6643.466 | 49.654 | 50.807 | 100.0% | N/A |
| W1 | `picoclaw` | 30 | 6777.264 | 8.767 | 7.357 | 100.0% | N/A |
| W2 | `picoclaw` | 30 | 4814.53 | 12.058 | 8.295 | 100.0% | N/A |
| W3 | `picoclaw` | 30 | 5689.306 | 61.931 | 50.143 | 100.0% | N/A |
| W4 | `picoclaw` | 30 | 88067.364 | 138.376 | 12.471 | 0.0% | N/A |
| W5 | `picoclaw` | 30 | 6573.059 | 9.596 | 7.42 | 100.0% | N/A |
| W1 | `python_native` | 30 | 6844.0 | 31.102 | 34.486 | 100.0% | N/A |
| W2 | `python_native` | 30 | 4859.0 | 34.197 | 34.496 | 100.0% | N/A |
| W3 | `python_native` | 30 | 5719.0 | 55.085 | 57.822 | 100.0% | N/A |
| W4 | `python_native` | 30 | 95109.0 | 188.901 | 34.523 | 0.0% | N/A |
| W5 | `python_native` | 30 | 3727.73 | 59.648 | 62.609 | 100.0% | 3.0 |

## Regime A (Cold Prefill) Summary

| Workload | Arm | n | $T_{\text{task}}$ Med (ms) | $T_{\text{orch}}$ Med (ms) | Peak Phys (MB) | Cache Hit % | W5 Score |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| W1 | `bun_minimal` | 30 | 53916.671 | 12.958 | 22.695 | 0.0% | N/A |
| W2 | `bun_minimal` | 30 | 52988.612 | 18.709 | 23.787 | 0.0% | N/A |
| W3 | `bun_minimal` | 30 | 59607.812 | 48.081 | 57.695 | 0.0% | N/A |
| W4 | `bun_minimal` | 30 | 594360.509 | 126.425 | 27.07 | 0.0% | N/A |
| W1 | `neural_baseline` | 30 | 51832.209 | 0.0 | 0.0 | 0.0% | N/A |
| W2 | `neural_baseline` | 30 | 51278.883 | 0.0 | 0.0 | 0.0% | N/A |
| W3 | `neural_baseline` | 30 | 57632.776 | 0.0 | 0.0 | 0.0% | N/A |
| W4 | `neural_baseline` | 30 | 581916.911 | 0.0 | 0.0 | 0.0% | N/A |
| W5 | `neural_baseline` | 30 | 53549.707 | 0.0 | 0.0 | 0.0% | N/A |
| W1 | `openclaw_full` | 30 | 227377.606 | 58.84 | 49.641 | 0.0% | N/A |
| W2 | `openclaw_full` | 30 | 220817.573 | 64.505 | 52.197 | 0.0% | N/A |
| W3 | `openclaw_full` | 30 | 234258.63 | 104.342 | 60.926 | 0.0% | N/A |
| W4 | `openclaw_full` | 30 | 2315918.34 | 331.383 | 52.115 | 0.0% | N/A |
| W1 | `openclaw_minimal` | 30 | 53731.85 | 48.797 | 49.594 | 0.0% | N/A |
| W2 | `openclaw_minimal` | 30 | 52368.717 | 53.185 | 52.09 | 0.0% | N/A |
| W3 | `openclaw_minimal` | 30 | 59220.222 | 94.375 | 61.016 | 0.0% | N/A |
| W4 | `openclaw_minimal` | 30 | 597352.549 | 206.485 | 52.129 | 0.0% | N/A |
| W5 | `openclaw_minimal` | 30 | 61589.892 | 49.327 | 49.506 | 0.0% | N/A |
| W1 | `picoclaw` | 30 | 53531.655 | 8.099 | 7.381 | 0.0% | N/A |
| W2 | `picoclaw` | 30 | 53264.031 | 11.434 | 8.297 | 0.0% | N/A |
| W3 | `picoclaw` | 30 | 59254.653 | 64.401 | 50.131 | 0.0% | N/A |
| W4 | `picoclaw` | 30 | 587365.401 | 137.537 | 11.918 | 0.0% | N/A |
| W5 | `picoclaw` | 30 | 61851.212 | 8.605 | 7.408 | 0.0% | N/A |
| W1 | `python_native` | 30 | 53734.0 | 35.174 | 34.441 | 0.0% | N/A |
| W2 | `python_native` | 30 | 53179.5 | 38.576 | 34.518 | 0.0% | N/A |
| W3 | `python_native` | 30 | 59429.0 | 56.276 | 57.873 | 0.0% | N/A |
| W4 | `python_native` | 30 | 593274.0 | 182.093 | 34.539 | 0.0% | N/A |
| W5 | `python_native` | 30 | 30606.635 | 124.806 | 62.641 | 0.0% | 3.0 |
