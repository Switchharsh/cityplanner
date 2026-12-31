# Tasks: Metro Evolver (Munich)

Work in order. Stop at each checkpoint and wait for approval. Tests marked **reference** must be written before the code they check and must not be changed to make the code pass. The lead writes those. The `builder` sub-agent does everything else.

The tick boxes are written by `scripts/gate.py`. `_Needs_` lists the tasks that must be done first, and subtasks run in order.

## Stage 1: Simulator

- [x] 1. Set up the project
  - Create the layout in design section 2, lock files, lint, type checks and `ci.yml`
  - The git repository and `.gitignore` already exist. Add to `.gitignore` where needed, and remove nothing from it
  - Create `config/munich.yaml` from design section 4.5
  - _Requirements: 3.5_

- [x] 2. Write the road simulator
  - [x] 2.1 **Reference:** write the Sioux Falls, Braess and flow-conservation tests, and a cached TNTP downloader
  - [x] 2.2 Implement `roads.py` until they pass
  - _Needs: 1_
  - _Requirements: 2.1 to 2.5_

- [x] 3. Build the city snapshot
  - [x] 3.1 Implement `fetch.py` with retries, caching and the manifest. If a source cannot be reached, stop and report it
  - [x] 3.2 Implement `snapshot.py` for zones, candidates, roads, rail and display layers
  - [x] 3.3 Implement `metro validate`, and print station counts, line counts and snapping distances
  - _Needs: 1_
  - _Requirements: 1.1 to 1.6_

- [x] 4. Implement demand
  - Gravity balancing, beta calibration and tests
  - _Needs: 3_
  - _Requirements: 3.1 to 3.4_

- [x] 5. Implement rail, mode choice and cost
  - [x] 5.1 **Reference:** hand-calculated five-station rail example and cost example, with the arithmetic in comments
  - [x] 5.2 Implement `rail.py`, `modes.py` and `cost.py`
  - _Needs: 1_
  - _Requirements: 4.1 to 4.3, 4.5, 5.1, 5.3_

- [ ] 6. Implement fast and full evaluation
  - Add the fast and full agreement test and a timing benchmark
  - Evaluate the baseline and the real network
  - _Needs: 2, 3, 4, 5_
  - _Requirements: 4.4, 5.2, 7.1_

- [ ] **Checkpoint 1.** Write `reports/stage-1.md` with test results, population total, number of U-Bahn stations and lines found, snapping distances, mode shares, the ten most congested roads, evaluation times and anything that looks implausible. Save a plain map of the real network as PNG. **Stop.**

## Stage 2: Evolution

- [ ] 7. Implement the genome
  - [ ] 7.1 **Reference:** validity properties for every operator plus repair
  - [ ] 7.2 Implement representation, mutation, crossover, repair and initial population
  - _Needs: 6_
  - _Requirements: 5.4, 6.1, 6.2_

- [ ] 8. Implement the evolution loop
  - [ ] 8.1 **Reference:** same-seed, stop-and-resume, monotonic champion and toy-city tests
  - [ ] 8.2 Implement `evolve.py`, state files, champion history and the finished rule
  - [ ] 8.3 Add the test that evolution cannot access the real U-Bahn
  - _Needs: 7_
  - _Requirements: 6.1 to 6.7_

- [ ] 9. Implement the comparison
  - Overlap, chance level, sensitivity and headline rules
  - Write `scripts/checkpoint-2.sh`: use one worker process per CPU core (`nproc`), with one maths-library thread each; evolve 20 generations as a pilot, exit with an error if fitness did not fall, then evolve to 300, compare and draw the maps
  - _Needs: 8_
  - _Requirements: 7.1 to 7.4_

- [ ] 10. Export website data
  - The website team has already fixed the format in `../metro-web/web/schemas/`. Copy that folder to `web/schemas/` and write files that match it, with `sample` set to false. Do not change the schemas. If one cannot hold a real result, log a blocking issue
  - File size checks and schema tests
  - _Needs: 9_
  - _Requirements: 7.5, 9.7_

- [ ] 11. Implement the nightly workflow
  - Test it with a manual 5-minute run. The schedule does nothing until checkpoint 2 is approved
  - _Needs: 9, 10_
  - _Requirements: 8.1 to 8.7_

- [ ] **Checkpoint 2.** `gate.py run` first runs `scripts/checkpoint-2.sh` without an agent. From its output, write `reports/stage-2.md` with the fitness curve, the champion compared with the real network and the random median, overlap against chance, and a map PNG of both networks. List any sign that evolution is exploiting a flaw in the model, such as stations bunching or needless parallel lines. **Stop.**

## Stage 3: Website

- [ ] 12. Bring in the website
  - Another team built it in `../metro-web`. Run `python3 scripts/import_web.py`, which copies it into `web/`. If it says the website is not finished, record `gate.py infra` with that message and stop
  - Run it on the real exported data and fix what the sample data hid: scale, labels, long names, empty values and the headline. No sample banner may show
  - _Needs: 10_
  - _Requirements: 9.1 to 9.9_

- [ ] 15. Test and prepare for launch
  - Playwright at both sizes, README, Cloudflare Pages settings and a share image made from the real result
  - _Needs: 12_
  - _Requirements: 9.1 to 9.9_

- [ ] **Checkpoint 3.** Write `reports/stage-3.md` with screenshots at both sizes, first-view download size, open issues and exact deployment steps. **Stop.**

## Stage 4: GPU and more cities

- [ ] 16. Score networks on the GPU
  - [ ] 16.1 **Reference:** GPU and CPU agreement tests from design section 13, skipped with a clear message when no GPU is available
  - [ ] 16.2 Implement `gpu.py` and `--device cpu|gpu` for `metro evolve`. First run `nvidia-smi` and a small CUDA calculation. If either fails, stop and report it: the owner must fix the driver
  - [ ] 16.3 Time the same 5 generations on all CPU cores and on the GPU, and record both in `DECISIONS.md`. If the GPU is not at least 3 times faster at population 2,000, log a blocking issue
  - _Needs: 15_
  - _Requirements: 10.1 to 10.5_

- [ ] 17. Add Berlin and Hamburg
  - Move everything specific to Munich out of the code and into `config/<city>.yaml`, including the study area, map projection, population range and rail route filters. Munich's results must not change
  - Build and validate one snapshot per city
  - _Needs: 15_
  - _Requirements: 11.1 to 11.3_

- [ ] 18. Add the city switch and the batch run
  - City switch on the website, loading each city's data only when chosen, tested with small pilot results
  - Write `scripts/checkpoint-4.sh` from design section 13
  - _Needs: 16, 17_
  - _Requirements: 11.4 to 11.6_

- [ ] **Checkpoint 4.** `gate.py run` first runs `scripts/checkpoint-4.sh` without an agent. From its output, write `reports/stage-4.md` with GPU and CPU times, the result for each city, how much the seeds differ, and anything implausible. **Stop.**

## Later, not now

Trams and buses, train crowding, visitors drawing their own line.
