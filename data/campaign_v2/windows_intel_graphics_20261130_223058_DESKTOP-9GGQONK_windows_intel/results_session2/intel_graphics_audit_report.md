# Windows Intel Graphics Dedicated Campaign Audit Report

- **Hardware:** `MSI Z97 XPOWER AC (MS-7914) | Intel(R) Core(TM) i7-4790K CPU @ 4.00GHz (4C/8T) | 15.88 GiB Shared RAM | Intel(R) HD Graphics 4600 (driver 20.19.15.4531, iGPU UMA, no dGPU)`
- **OS:** `Microsoft Windows 10 Pro 22H2 (Build 19045.6466, kernel 10.0.19041.6456, 64 bits)`
- **Execution Backend / Offload:** `llama.cpp_cpu_avx2_intel_igpu_host` (`-ngl 0`)
- **Explicit-NA & Zero-NVML Compliance:** Verified (`nvidia-smi` / NVML never invoked; unavailable user-mode counters explicitly recorded as `N/A`).

## Regime B (Warm KV-Cache) Summary

| Workload | Arm | n | $T_{\text{task}}$ Med (ms) | $T_{\text{orch}}$ Med (ms) | Peak Phys (MB) | Cache Hit % | W5 Score |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| W1 | `bun_minimal` | 30 | 6999.159 | 12.672 | 22.936 | 100.0% | N/A |
| W2 | `bun_minimal` | 30 | 5045.3 | 18.885 | 24.094 | 100.0% | N/A |
| W3 | `bun_minimal` | 30 | 5335.226 | 47.048 | 57.664 | 100.0% | N/A |
| W4 | `bun_minimal` | 30 | 96664.126 | 123.48 | 27.711 | 0.0% | N/A |
| W1 | `neural_baseline` | 30 | 6597.161 | 0.0 | 0.0 | 100.0% | N/A |
| W2 | `neural_baseline` | 30 | 4734.785 | 0.0 | 0.0 | 100.0% | N/A |
| W3 | `neural_baseline` | 30 | 4995.9 | 0.0 | 0.0 | 100.0% | N/A |
| W4 | `neural_baseline` | 30 | 91969.984 | 0.0 | 0.0 | 0.0% | N/A |
| W5 | `neural_baseline` | 30 | 5224.072 | 0.0 | 0.0 | 100.0% | N/A |
| W1 | `openclaw_full` | 30 | 17273.076 | 59.704 | 53.516 | 100.0% | N/A |
| W2 | `openclaw_full` | 30 | 12026.976 | 65.398 | 56.039 | 100.0% | N/A |
| W3 | `openclaw_full` | 30 | 15774.777 | 102.463 | 69.309 | 100.0% | N/A |
| W4 | `openclaw_full` | 30 | 245451.501 | 329.988 | 56.035 | 0.0% | N/A |
| W1 | `openclaw_minimal` | 30 | 7087.641 | 49.003 | 53.496 | 100.0% | N/A |
| W2 | `openclaw_minimal` | 30 | 5020.335 | 53.892 | 56.016 | 100.0% | N/A |
| W3 | `openclaw_minimal` | 30 | 5479.484 | 93.673 | 69.289 | 100.0% | N/A |
| W4 | `openclaw_minimal` | 30 | 96112.385 | 202.519 | 56.01 | 0.0% | N/A |
| W5 | `openclaw_minimal` | 30 | 6638.858 | 48.563 | 50.777 | 100.0% | N/A |
| W1 | `picoclaw` | 30 | 6999.131 | 7.774 | 7.356 | 100.0% | N/A |
| W2 | `picoclaw` | 30 | 4975.122 | 11.068 | 8.281 | 100.0% | N/A |
| W3 | `picoclaw` | 30 | 5400.839 | 61.39 | 50.135 | 100.0% | N/A |
| W4 | `picoclaw` | 30 | 91020.387 | 128.931 | 12.426 | 0.0% | N/A |
| W5 | `picoclaw` | 30 | 6536.197 | 8.423 | 7.424 | 100.0% | N/A |
| W1 | `python_native` | 30 | 7007.5 | 29.488 | 34.484 | 100.0% | N/A |
| W2 | `python_native` | 30 | 5039.5 | 35.8 | 34.5 | 100.0% | N/A |
| W3 | `python_native` | 30 | 5281.5 | 55.498 | 57.818 | 100.0% | N/A |
| W4 | `python_native` | 30 | 96726.5 | 179.793 | 34.516 | 0.0% | N/A |
| W5 | `python_native` | 30 | 3736.135 | 66.399 | 62.605 | 100.0% | 3.0 |

## Regime A (Cold Prefill) Summary

| Workload | Arm | n | $T_{\text{task}}$ Med (ms) | $T_{\text{orch}}$ Med (ms) | Peak Phys (MB) | Cache Hit % | W5 Score |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| W1 | `bun_minimal` | 30 | 54258.654 | 18.239 | 22.693 | 0.0% | N/A |
| W2 | `bun_minimal` | 30 | 52883.032 | 18.462 | 23.791 | 0.0% | N/A |
| W3 | `bun_minimal` | 30 | 60708.602 | 86.338 | 57.838 | 0.0% | N/A |
| W4 | `bun_minimal` | 30 | 609133.847 | 149.157 | 27.09 | 0.0% | N/A |
| W1 | `neural_baseline` | 30 | 51965.847 | 0.0 | 0.0 | 0.0% | N/A |
| W2 | `neural_baseline` | 30 | 51217.999 | 0.0 | 0.0 | 0.0% | N/A |
| W3 | `neural_baseline` | 30 | 58061.582 | 0.0 | 0.0 | 0.0% | N/A |
| W4 | `neural_baseline` | 30 | 589296.419 | 0.0 | 0.0 | 0.0% | N/A |
| W5 | `neural_baseline` | 30 | 53276.022 | 0.0 | 0.0 | 0.0% | N/A |
| W1 | `openclaw_full` | 30 | 228971.317 | 59.534 | 52.139 | 0.0% | N/A |
| W2 | `openclaw_full` | 30 | 223303.251 | 64.485 | 54.547 | 0.0% | N/A |
| W3 | `openclaw_full` | 30 | 236312.211 | 101.37 | 63.764 | 0.0% | N/A |
| W4 | `openclaw_full` | 30 | 2387403.205 | 332.743 | 54.598 | 0.0% | N/A |
| W1 | `openclaw_minimal` | 30 | 54365.834 | 48.44 | 51.988 | 0.0% | N/A |
| W2 | `openclaw_minimal` | 30 | 52893.74 | 55.082 | 54.594 | 0.0% | N/A |
| W3 | `openclaw_minimal` | 30 | 59969.64 | 106.256 | 62.119 | 0.0% | N/A |
| W4 | `openclaw_minimal` | 30 | 609747.136 | 203.45 | 54.568 | 0.0% | N/A |
| W5 | `openclaw_minimal` | 30 | 61870.616 | 50.889 | 52.02 | 0.0% | N/A |
| W1 | `picoclaw` | 30 | 54295.865 | 8.143 | 7.371 | 0.0% | N/A |
| W2 | `picoclaw` | 30 | 53068.116 | 11.551 | 8.26 | 0.0% | N/A |
| W3 | `picoclaw` | 30 | 60191.555 | 131.668 | 50.182 | 0.0% | N/A |
| W4 | `picoclaw` | 30 | 595827.725 | 135.41 | 12.016 | 0.0% | N/A |
| W5 | `picoclaw` | 30 | 62957.463 | 1278.537 | 7.393 | 0.0% | N/A |
| W1 | `python_native` | 30 | 54523.5 | 115.68 | 34.436 | 0.0% | N/A |
| W2 | `python_native` | 30 | 54039.5 | 40.769 | 34.508 | 0.0% | N/A |
| W3 | `python_native` | 30 | 60172.0 | 66.489 | 57.875 | 0.0% | N/A |
| W4 | `python_native` | 30 | 610617.5 | 268.98 | 34.566 | 0.0% | N/A |
| W5 | `python_native` | 30 | 31442.664 | 152.924 | 62.637 | 0.0% | 3.0 |
